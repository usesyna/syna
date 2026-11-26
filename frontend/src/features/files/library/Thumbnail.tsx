import { useEffect, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { FileKindIcon } from '@/features/files/FileKindIcon'
import { kindOfName } from '@/features/files/limits'
import { cn } from '@/lib/cn'
import { fileContentUrl } from './api'
import type { ProjectFile } from './api'

/** Where a preview is drawn: a row, a batch's filmstrip, the side panel or Quick Look. */
export type ThumbnailSize = 'row' | 'film' | 'panel' | 'stage'

type Previewed = Pick<
  ProjectFile,
  'attachment_id' | 'name' | 'content_type' | 'type_group' | 'size_bytes'
>

// The server shows these in the browser; anything else is a download.
const INLINE_IMAGES = new Set(['image/png', 'image/jpeg', 'image/gif', 'image/webp'])
// Thumbnails are full downloads: past this an image shows its icon instead.
const MAX_IMAGE_BYTES = 8 * 1024 * 1024
const MAX_PDF_BYTES = 25 * 1024 * 1024
const MAX_TEXT_BYTES = 2 * 1024 * 1024
const TEXT_EXTENSIONS = new Set(['txt', 'md', 'markdown', 'csv', 'html', 'htm', 'json', 'log'])

export function extensionOf(name: string): string {
  return name.includes('.') ? name.slice(name.lastIndexOf('.') + 1).toLowerCase() : ''
}

export function isImagePreview(file: Previewed): boolean {
  return INLINE_IMAGES.has(file.content_type) && file.size_bytes <= MAX_IMAGE_BYTES
}

function isPdfPreview(file: Previewed): boolean {
  return file.type_group === 'pdf' && file.size_bytes <= MAX_PDF_BYTES
}

function isTextPreview(file: Previewed): boolean {
  return (
    file.size_bytes <= MAX_TEXT_BYTES &&
    (file.content_type.startsWith('text/') || TEXT_EXTENSIONS.has(extensionOf(file.name)))
  )
}

const large = (size: ThumbnailSize) => size === 'panel' || size === 'stage'

/**
 * The preview of a file: the image itself, the first page of a PDF, the first
 * lines of a text file (shown as text, never rendered) or the glyph of its kind.
 * It fills the box its parent gives it.
 */
export function Thumbnail({
  file,
  size,
  className,
}: {
  file: Previewed
  size: ThumbnailSize
  className?: string
}) {
  const [failed, setFailed] = useState(false)
  let content
  if (!failed && isImagePreview(file)) {
    content = (
      <img
        src={fileContentUrl(file)}
        alt=""
        loading="lazy"
        decoding="async"
        draggable={false}
        onError={() => setFailed(true)}
        className={cn('size-full', large(size) ? 'object-contain' : 'object-cover')}
      />
    )
  } else if (!failed && isPdfPreview(file)) {
    content = <PdfPage file={file} size={size} onFail={() => setFailed(true)} />
  } else if (!failed && large(size) && isTextPreview(file)) {
    content = <TextLines file={file} onFail={() => setFailed(true)} />
  } else {
    content = <KindGlyph file={file} size={size} />
  }
  return (
    <span
      // Rows and filmstrips repeat the name beside them; the large preview is content.
      aria-hidden={size === 'row' || size === 'film' || undefined}
      className={cn('relative grid size-full place-items-center overflow-hidden', className)}
    >
      {content}
    </span>
  )
}

function KindGlyph({ file, size }: { file: Previewed; size: ThumbnailSize }) {
  const extension = extensionOf(file.name)
  return (
    <span className="grid place-items-center gap-1.5 text-fg-subtle">
      <FileKindIcon
        kind={kindOfName(file.name)}
        className={large(size) ? 'size-9 stroke-[1.25]' : size === 'film' ? 'size-4' : 'size-3.5'}
      />
      {large(size) && extension ? (
        <span className="text-2xs font-semibold tracking-[0.04em] uppercase">{extension}</span>
      ) : null}
    </span>
  )
}

// ---- PDF: the first page, rendered in the browser two at a time ----

const pdfCache = new Map<string, string>()
const MAX_CACHED = 240
let running = 0
const waiting: (() => void)[] = []

function slot(): Promise<() => void> {
  return new Promise((resolve) => {
    const start = () => {
      running += 1
      let released = false
      resolve(() => {
        if (released) return
        released = true
        running -= 1
        waiting.shift()?.()
      })
    }
    if (running < 2) start()
    else waiting.push(start)
  })
}

function remember(key: string, url: string) {
  pdfCache.set(key, url)
  if (pdfCache.size > MAX_CACHED) {
    const oldest = pdfCache.keys().next().value
    if (oldest !== undefined) {
      URL.revokeObjectURL(pdfCache.get(oldest) ?? '')
      pdfCache.delete(oldest)
    }
  }
}

function PdfPage({
  file,
  size,
  onFail,
}: {
  file: Previewed
  size: ThumbnailSize
  onFail: () => void
}) {
  const key = `${file.attachment_id}:${large(size) ? 'large' : 'small'}`
  const [src, setSrc] = useState(() => pdfCache.get(key) ?? null)
  const host = useRef<HTMLSpanElement>(null)
  const fail = useRef(onFail)
  useEffect(() => {
    fail.current = onFail
  })

  useEffect(() => {
    if (pdfCache.has(key) || !host.current) return
    const controller = new AbortController()
    let release: (() => void) | null = null
    const width = (large(size) ? 900 : 120) * Math.min(window.devicePixelRatio || 1, 2)
    const render = async () => {
      release = await slot()
      // The document is let go as soon as its first page is drawn, or the row leaves.
      const opened = new AbortController()
      controller.signal.addEventListener('abort', () => opened.abort(), { once: true })
      try {
        controller.signal.throwIfAborted()
        const { loadPdf, drawPdfPage } = await import('@/features/pages/editor/renderPdfThumbnail')
        const pdf = await loadPdf(fileContentUrl(file), opened.signal)
        const canvas = await drawPdfPage(pdf, 1, width, opened.signal, () => {})
        const blob = await new Promise<Blob | null>((resolve) =>
          canvas.toBlob(resolve, 'image/webp', 0.86),
        )
        opened.abort()
        if (!blob) throw new Error('empty page')
        const url = URL.createObjectURL(blob)
        remember(key, url)
        if (!controller.signal.aborted) setSrc(url)
      } catch {
        if (!controller.signal.aborted) fail.current()
      } finally {
        release?.()
      }
    }
    // Only what scrolls into view is drawn.
    const observer = new IntersectionObserver(
      (entries) => {
        if (entries.some((entry) => entry.isIntersecting)) {
          observer.disconnect()
          void render()
        }
      },
      { rootMargin: '200px' },
    )
    observer.observe(host.current)
    return () => {
      observer.disconnect()
      controller.abort()
      release?.()
    }
  }, [key, file, size])

  return (
    <span ref={host} className="grid size-full place-items-center">
      {src ? (
        <img
          src={src}
          alt=""
          draggable={false}
          className={cn(
            large(size)
              ? 'max-h-full max-w-full shadow-pop'
              : 'h-[88%] w-auto shadow-[0_0_0_1px_var(--color-border)]',
          )}
        />
      ) : (
        <KindGlyph file={file} size={size} />
      )}
    </span>
  )
}

// ---- Text: the first lines, as text ----

function TextLines({ file, onFail }: { file: Previewed; onFail: () => void }) {
  const { t } = useTranslation('files')
  const [text, setText] = useState<string | null>(null)
  const fail = useRef(onFail)
  useEffect(() => {
    fail.current = onFail
  })
  useEffect(() => {
    const controller = new AbortController()
    fetch(fileContentUrl(file), {
      credentials: 'same-origin',
      headers: { Range: 'bytes=0-8191' },
      signal: controller.signal,
    })
      .then(async (response) => {
        if (!response.ok) throw new Error(String(response.status))
        const body = await response.text()
        setText(body.slice(0, 8192))
      })
      .catch(() => {
        if (!controller.signal.aborted) fail.current()
      })
    return () => controller.abort()
  }, [file])
  return (
    <pre
      aria-label={t('library.preview.textLabel')}
      className="size-full overflow-hidden bg-raised p-4 font-mono text-xs leading-relaxed whitespace-pre-wrap text-fg-muted [mask-image:linear-gradient(to_bottom,black_70%,transparent)]"
    >
      {text ?? ''}
    </pre>
  )
}
