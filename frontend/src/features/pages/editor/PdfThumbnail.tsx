import type { PDFDocumentProxy } from 'pdfjs-dist'
import { useCallback, useEffect, useRef, useState } from 'react'
import type { RefObject } from 'react'
import { FileKindIcon } from '@/features/files/FileKindIcon'
import { cn } from '@/lib/cn'
import type { PdfPageCache } from './fileAttachment'

export type PdfDocument = {
  url: string
  pdf: PDFDocumentProxy
  ratio: number
}

export function usePdfDocument(url: string, enabled: boolean) {
  const [document, setDocument] = useState<PdfDocument>()
  const [details, setDetails] = useState<{ url: string; count: number; ratio: number }>()
  const [failedUrl, setFailedUrl] = useState<string>()

  useEffect(() => {
    if (!enabled) return
    const controller = new AbortController()
    const { signal } = controller
    void import('./renderPdfThumbnail')
      .then(({ loadPdf }) => loadPdf(url, signal))
      .then(async (pdf) => {
        signal.throwIfAborted()
        const page = await pdf.getPage(1)
        const { width, height } = page.getViewport({ scale: 1 })
        if (!signal.aborted) {
          setFailedUrl(undefined)
          const ratio = height / width
          setDocument({ url, pdf, ratio })
          setDetails({ url, count: pdf.numPages, ratio })
        }
      })
      .catch(() => {
        if (!signal.aborted) {
          setFailedUrl(url)
          controller.abort()
        }
      })
    return () => {
      controller.abort()
      setDocument(undefined)
      setFailedUrl(undefined)
    }
  }, [enabled, url])

  return {
    document: enabled && document?.url === url ? document : undefined,
    failed: enabled && failedUrl === url,
    details: details?.url === url ? details : undefined,
  }
}

const visibility = new Map<Element, (visible: boolean) => void>()
let observer: IntersectionObserver | undefined

export function useVisible(
  ref: RefObject<Element | null>,
  active = true,
  onChange?: (visible: boolean) => void,
) {
  const [visible, setVisible] = useState(false)
  useEffect(() => {
    const element = ref.current
    if (!element || !active) return
    observer ??= new IntersectionObserver((entries) => {
      for (const entry of entries) visibility.get(entry.target)?.(entry.isIntersecting)
    })
    visibility.set(element, (isVisible) => {
      setVisible(isVisible)
      onChange?.(isVisible)
    })
    observer.observe(element)
    return () => {
      visibility.delete(element)
      observer?.unobserve(element)
      if (!visibility.size) {
        observer?.disconnect()
        observer = undefined
      }
      setVisible(false)
    }
  }, [active, onChange, ref])
  return active && visible
}

export function useElementSize(ref: RefObject<HTMLElement | null>, active = true) {
  const [size, setSize] = useState({ width: 0, height: 0 })
  useEffect(() => {
    const element = ref.current
    if (!element || !active) return
    let frame = 0
    const measure = () => {
      const style = getComputedStyle(element)
      const padding = (value: string) => parseFloat(value) || 0
      const width = Math.max(
        0,
        element.clientWidth - padding(style.paddingLeft) - padding(style.paddingRight),
      )
      const height = Math.max(
        0,
        element.clientHeight - padding(style.paddingTop) - padding(style.paddingBottom),
      )
      setSize((current) =>
        current.width === width && current.height === height ? current : { width, height },
      )
    }
    measure()
    const observer = new ResizeObserver(() => {
      cancelAnimationFrame(frame)
      frame = requestAnimationFrame(measure)
    })
    observer.observe(element)
    return () => {
      observer.disconnect()
      cancelAnimationFrame(frame)
    }
  }, [active, ref])
  return size
}

/** A document page, rasterized at its displayed size only while visible. */
export function PdfThumbnail({
  document,
  cache,
  page,
  width,
  label,
  error,
  active = true,
  className,
  onAspectRatio,
}: {
  document: PdfDocument
  cache: PdfPageCache
  page: number
  width: number
  label?: string
  error?: string
  active?: boolean
  className?: string
  onAspectRatio?: (ratio: number) => void
}) {
  const region = useRef<HTMLDivElement>(null)
  const [ratio, setRatio] = useState(document.ratio)
  const [rendered, setRendered] = useState<HTMLCanvasElement>()
  const clearHiddenPage = useCallback((isVisible: boolean) => {
    if (!isVisible) setRendered(undefined)
  }, [])
  const visible = useVisible(region, width > 0, clearHiddenPage)
  const [failed, setFailed] = useState<string>()
  const pixels = Math.ceil((width * (window.devicePixelRatio || 1)) / 32) * 32
  const key = `${page}:${pixels}`
  const copyCanvas = useCallback(
    (target: HTMLCanvasElement | null) => {
      if (!target || !rendered) return
      target.width = rendered.width
      target.height = rendered.height
      target.getContext('2d')?.drawImage(rendered, 0, 0)
    },
    [rendered],
  )

  useEffect(() => {
    onAspectRatio?.(ratio)
  }, [onAspectRatio, ratio])

  useEffect(() => {
    if (!active || !visible || !pixels) return
    const controller = new AbortController()
    const { signal } = controller

    async function renderPage() {
      const cached = cache.get(key)
      if (cached) return cached
      const { drawPdfPage } = await import('./renderPdfThumbnail')
      signal.throwIfAborted()
      let aspectRatio = document.ratio
      const canvas = await drawPdfPage(document.pdf, page, pixels, signal, (ratio) => {
        aspectRatio = ratio
      })
      const raster = { canvas, ratio: aspectRatio }
      if (!signal.aborted) cache.set(key, raster)
      return raster
    }

    void renderPage()
      .then(({ canvas, ratio }) => {
        if (signal.aborted) return
        setRatio(ratio)
        setRendered(canvas)
      })
      .catch(() => {
        if (!signal.aborted) setFailed(key)
      })
    return () => controller.abort()
  }, [active, cache, document, key, page, pixels, visible])

  return (
    <div
      ref={region}
      className={cn('relative shrink-0 overflow-hidden bg-raised', className)}
      style={{ width, aspectRatio: 1 / ratio }}
    >
      {rendered && (
        <canvas
          role={label ? 'img' : undefined}
          aria-label={label}
          aria-hidden={!label || undefined}
          className="absolute inset-0 size-full"
          ref={copyCanvas}
        />
      )}
      {failed === key && !rendered && error && (
        <p className="absolute inset-x-0 top-0 p-3 text-center text-sm text-fg-muted">{error}</p>
      )}
    </div>
  )
}

export function FileBadge({ kind }: { kind: Parameters<typeof FileKindIcon>[0]['kind'] }) {
  return (
    <span className="grid size-9 shrink-0 place-items-center rounded-sm bg-secondary-soft">
      <FileKindIcon kind={kind} className="size-4.5 text-secondary-text" />
    </span>
  )
}
