import {
  ChevronLeft,
  ChevronRight,
  Download,
  ExternalLink,
  Maximize,
  Minus,
  Plus,
  X,
} from 'lucide-react'
import { Dialog as DialogPrimitive } from 'radix-ui'
import { useEffect, useLayoutEffect, useRef, useState } from 'react'
import type { CSSProperties } from 'react'
import { useTranslation } from 'react-i18next'
import { IconButton, buttonVariants } from '@/components/ui/Button'
import { DialogClose, veilClasses } from '@/components/ui/Dialog'
import { iconSm } from '@/components/ui/icon'
import { ModalLayer } from '@/components/ui/layer'
import type { FileKind } from '@/features/files/limits'
import { cn } from '@/lib/cn'
import type { PdfPageCache } from './fileAttachment'
import { FileBadge, PdfThumbnail, useElementSize } from './PdfThumbnail'
import type { PdfDocument } from './PdfThumbnail'

const TEXT_KINDS = new Set<FileKind>(['text', 'markdown', 'csv', 'html'])
const TEXT_LIMIT = 64 * 1024

export function FilePreviewDialog({
  url,
  name,
  kind,
  document,
  failed,
  cache,
  open,
  startPage,
  origin,
  close,
  returnFocus,
}: {
  url: string
  name: string
  kind: FileKind
  document?: PdfDocument
  failed: boolean
  cache: PdfPageCache
  open: boolean
  startPage: number
  origin?: DOMRect
  close: () => void
  returnFocus: () => void
}) {
  const { t } = useTranslation(['pages', 'files'])
  const [tabUrl, setTabUrl] = useState<string>()
  const overlay = useRef<HTMLDivElement>(null)
  const pdf = document?.pdf

  useEffect(() => {
    if (!open || !pdf) return
    let cancelled = false
    let objectUrl: string | undefined
    void pdf
      .getData()
      .then((data) => {
        if (cancelled || new TextDecoder().decode(data.subarray(0, 5)) !== '%PDF-') return
        const bytes =
          data.buffer instanceof ArrayBuffer
            ? new Uint8Array(data.buffer, data.byteOffset, data.byteLength)
            : data.slice()
        objectUrl = URL.createObjectURL(new Blob([bytes], { type: 'application/pdf' }))
        setTabUrl(objectUrl)
      })
      .catch(() => {})
    return () => {
      cancelled = true
      if (objectUrl) URL.revokeObjectURL(objectUrl)
      setTabUrl(undefined)
    }
  }, [open, pdf])

  const originStyle = origin && {
    '--quick-look-x': `${origin.x + origin.width / 2 - window.innerWidth / 2}px`,
    '--quick-look-y': `${origin.y + origin.height / 2 - window.innerHeight / 2}px`,
  }

  return (
    <DialogPrimitive.Portal>
      <DialogPrimitive.Overlay className={cn(veilClasses, 'syna-quick-look-veil')} />
      <DialogPrimitive.Content
        ref={overlay}
        className="syna-quick-look fixed z-(--z-modal) flex min-w-0 flex-col overflow-hidden text-fg outline-none"
        style={originStyle as CSSProperties}
        aria-describedby={undefined}
        onOpenAutoFocus={(event) => {
          event.preventDefault()
          overlay.current?.focus()
        }}
        onCloseAutoFocus={(event) => {
          event.preventDefault()
          returnFocus()
        }}
        onKeyDown={(event) => {
          event.stopPropagation()
          if (event.key === ' ') {
            event.preventDefault()
            close()
          }
        }}
      >
        <ModalLayer>
          <header className="glass-chrome flex min-w-0 items-center gap-2 border-b border-glass-divider px-3 py-2">
            <FileBadge kind={kind} />
            <DialogPrimitive.Title
              className="min-w-0 flex-1 truncate text-sm font-semibold"
              title={name}
            >
              {name}
            </DialogPrimitive.Title>
            <a
              href={url}
              download={name}
              aria-label={t('files:detail.downloadName', { name })}
              title={t('files:detail.download')}
              className={buttonVariants({ variant: 'ghost', size: 'md', iconOnly: true })}
            >
              <Download aria-hidden className={iconSm} />
            </a>
            {kind === 'pdf' && (
              <a
                href={tabUrl}
                target="_blank"
                rel="noopener noreferrer"
                aria-disabled={!tabUrl || undefined}
                aria-label={t('file.newTab')}
                title={t('file.newTab')}
                className={buttonVariants({ variant: 'ghost', size: 'md', iconOnly: true })}
              >
                <ExternalLink aria-hidden className={iconSm} />
              </a>
            )}
            <DialogClose asChild>
              <IconButton
                label={t('ui.close', { ns: 'common' })}
                size="md"
                icon={<X aria-hidden />}
              />
            </DialogClose>
          </header>
          {kind === 'pdf' ? (
            document ? (
              <PdfPages document={document} cache={cache} active={open} startPage={startPage} />
            ) : (
              <div
                role="status"
                className="flex flex-1 items-center justify-center bg-subtle p-6 text-sm text-fg-muted"
              >
                {t(failed ? 'file.noViewer' : 'file.loading')}
              </div>
            )
          ) : (
            <TextPreview url={url} kind={kind} active={open} />
          )}
        </ModalLayer>
      </DialogPrimitive.Content>
    </DialogPrimitive.Portal>
  )
}

function TextPreview({ url, kind, active }: { url: string; kind: FileKind; active: boolean }) {
  const { t } = useTranslation('pages')
  const [text, setText] = useState<string | null>()
  const supported = TEXT_KINDS.has(kind)
  useEffect(() => {
    if (!active || !supported) return
    const controller = new AbortController()
    void fetch(url, { credentials: 'same-origin', signal: controller.signal })
      .then(async (response) => {
        if (!response.ok) throw new Error('File download failed')
        const blob = await response.blob()
        const result = await blob.slice(0, TEXT_LIMIT).text()
        if (!controller.signal.aborted) setText(blob.size > TEXT_LIMIT ? `${result}…` : result)
      })
      .catch(() => {
        if (!controller.signal.aborted) setText(null)
      })
    return () => controller.abort()
  }, [active, supported, url])

  return (
    <div className="min-h-0 flex-1 overflow-auto bg-surface p-5 text-sm text-fg-muted">
      {supported && typeof text === 'string' ? (
        <pre className="break-words whitespace-pre-wrap text-fg">{text}</pre>
      ) : (
        <p role="status">{t(supported && text === undefined ? 'file.loading' : 'file.noViewer')}</p>
      )}
    </div>
  )
}

function PdfPages({
  document,
  cache,
  active,
  startPage,
}: {
  document: PdfDocument
  cache: PdfPageCache
  active: boolean
  startPage: number
}) {
  const { t } = useTranslation('pages')
  const scroller = useRef<HTMLDivElement>(null)
  const column = useRef<HTMLDivElement>(null)
  const rail = useRef<HTMLDivElement>(null)
  const railSize = useElementSize(rail)
  const { width, height } = useElementSize(scroller)
  const pageCount = document.pdf.numPages
  const [current, setCurrent] = useState(Math.min(startPage, pageCount))
  const [zoom, setZoom] = useState<number | 'fit'>(1)
  const [currentRatio, setCurrentRatio] = useState(document.ratio)
  const currentRef = useRef(current)
  const readingWidth = Math.min(width, 800)
  const fitPageWidth = Math.min(readingWidth, height / currentRatio)
  const pageWidth = Math.floor(zoom === 'fit' ? fitPageWidth : readingWidth * zoom)

  function navigate(page: number) {
    const next = Math.max(1, Math.min(pageCount, page))
    const pages = column.current
    const child = pages?.children[next - 1] as HTMLElement | undefined
    const viewport = scroller.current
    if (!child || !viewport || !pages) return
    viewport.scrollTop = child.offsetTop - pages.offsetTop
    currentRef.current = next
    setCurrent(next)
  }

  useLayoutEffect(() => {
    const viewport = scroller.current
    const pages = column.current
    const page = pages?.children[currentRef.current - 1] as HTMLElement | undefined
    if (viewport && page && pages) viewport.scrollTop = page.offsetTop - pages.offsetTop
  }, [pageWidth])

  useEffect(() => {
    const thumbnail = rail.current?.children[current - 1] as HTMLElement | undefined
    const viewport = rail.current
    if (!thumbnail || !viewport) return
    if (thumbnail.offsetTop < viewport.scrollTop) viewport.scrollTop = thumbnail.offsetTop
    if (thumbnail.offsetTop + thumbnail.offsetHeight > viewport.scrollTop + viewport.clientHeight) {
      viewport.scrollTop = thumbnail.offsetTop + thumbnail.offsetHeight - viewport.clientHeight
    }
  }, [current, railSize.width])

  function trackPage() {
    const viewport = scroller.current
    const pages = column.current?.children
    if (!viewport || !pages?.length) return
    const line = viewport.scrollTop + Math.min(viewport.clientHeight / 3, 96)
    let first = 0
    let last = pages.length - 1
    while (first < last) {
      const middle = Math.ceil((first + last) / 2)
      if ((pages[middle] as HTMLElement).offsetTop <= line) first = middle
      else last = middle - 1
    }
    const next =
      viewport.scrollTop > 0 &&
      viewport.scrollTop + viewport.clientHeight >= viewport.scrollHeight - 1
        ? pageCount
        : first + 1
    currentRef.current = next
    setCurrent(next)
  }

  function adjustZoom(direction: number) {
    const fit = pageWidth / Math.max(1, readingWidth)
    const factor = zoom === 'fit' ? fit : zoom
    setZoom(Math.max(0.25, Math.min(3, Math.round((factor + direction * 0.25) * 100) / 100)))
  }

  function onKeyDown(event: KeyboardEvent) {
    const { key, metaKey, ctrlKey, altKey } = event
    if (altKey) return
    if (metaKey || ctrlKey) {
      if (key === '0') setZoom('fit')
      else if (key === '+' || key === '=') adjustZoom(1)
      else if (key === '-') adjustZoom(-1)
      else return
    } else if (['ArrowLeft', 'ArrowUp', 'PageUp'].includes(key)) navigate(current - 1)
    else if (['ArrowRight', 'ArrowDown', 'PageDown'].includes(key)) navigate(current + 1)
    else return
    event.preventDefault()
  }

  // Keyboard input starts on the dialog itself, including before any controls are focused.
  useEffect(() => {
    const dialog = scroller.current?.closest<HTMLElement>('[role="dialog"]')
    if (!active || !dialog) return
    dialog.addEventListener('keydown', onKeyDown)
    return () => dialog.removeEventListener('keydown', onKeyDown)
  })

  const pages = Array.from({ length: pageCount }, (_, index) => index + 1)
  const indicator = t('file.pagePosition', { page: current, count: pageCount })
  return (
    <div className="flex min-h-0 flex-1 flex-col">
      <div className="flex min-h-0 flex-1 bg-muted">
        <div
          ref={rail}
          aria-label={t('file.pageThumbnails')}
          className="relative hidden w-34 shrink-0 flex-col gap-2 overflow-auto border-r border-border bg-panel p-2 lg:flex"
        >
          {pages.map((page) => (
            <button
              key={page}
              type="button"
              aria-label={t('file.goToPage', { page })}
              aria-current={page === current ? 'page' : undefined}
              className="grid shrink-0 cursor-pointer justify-items-center gap-1 rounded-md border border-transparent p-2 text-xs text-fg-muted hover:bg-subtle focus-visible:shadow-focus focus-visible:outline-none aria-[current=page]:border-border-control aria-[current=page]:bg-secondary-soft"
              onClick={() => navigate(page)}
            >
              <PdfThumbnail
                document={document}
                cache={cache}
                page={page}
                width={railSize.width ? 72 : 0}
                active={active}
                className="rounded-xs shadow-control"
              />
              <span className="tabular-nums">{page}</span>
            </button>
          ))}
        </div>
        <div
          ref={scroller}
          onScroll={trackPage}
          className="relative min-w-0 flex-1 overflow-auto overscroll-contain p-4"
          aria-label={t('file.documentPages')}
          tabIndex={0}
        >
          <div ref={column} className="flex w-max min-w-full flex-col items-center gap-4">
            {pages.map((page) => (
              <div key={page} className="shrink-0">
                <PdfThumbnail
                  document={document}
                  cache={cache}
                  page={page}
                  width={pageWidth}
                  active={active}
                  onAspectRatio={page === current ? setCurrentRatio : undefined}
                  label={t('file.pdfPage', { page })}
                  error={t('file.noViewer')}
                  className="shadow-control"
                />
              </div>
            ))}
          </div>
        </div>
      </div>
      <footer className="glass-chrome flex flex-wrap items-center justify-between gap-x-2 border-t border-glass-divider px-2 py-1">
        <div className="flex items-center">
          <IconButton
            size="md"
            label={t('file.previousPage')}
            disabled={current === 1}
            icon={<ChevronLeft aria-hidden />}
            onClick={() => navigate(current - 1)}
          />
          <output
            className="px-1 text-center text-xs text-fg-muted tabular-nums"
            aria-label={t('file.currentPage')}
          >
            {indicator}
          </output>
          <IconButton
            size="md"
            label={t('file.nextPage')}
            disabled={current === pageCount}
            icon={<ChevronRight aria-hidden />}
            onClick={() => navigate(current + 1)}
          />
        </div>
        <div className="flex items-center">
          <IconButton
            size="md"
            label={t('file.zoomOut')}
            disabled={zoom === 0.25}
            icon={<Minus aria-hidden />}
            onClick={() => adjustZoom(-1)}
          />
          <output
            className="min-w-11 px-1 text-center text-xs text-fg-muted tabular-nums"
            aria-label={t('file.zoom')}
          >
            {zoom === 'fit'
              ? t('file.fit')
              : t('file.zoomPercent', { percent: Math.round(zoom * 100) })}
          </output>
          <IconButton
            size="md"
            label={t('file.zoomIn')}
            disabled={zoom === 3}
            icon={<Plus aria-hidden />}
            onClick={() => adjustZoom(1)}
          />
          <IconButton
            size="md"
            label={t('file.fitPage')}
            aria-pressed={zoom === 'fit'}
            icon={<Maximize aria-hidden />}
            onClick={() => setZoom('fit')}
          />
        </div>
      </footer>
    </div>
  )
}
