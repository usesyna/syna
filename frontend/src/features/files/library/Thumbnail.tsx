import { useEffect, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { FileKindIcon } from '@/features/files/FileKindIcon'
import { kindOfName } from '@/features/files/limits'
import { cn } from '@/lib/cn'
import { isAway, mayShow, onForget, roundNow } from '@/lib/offline'
import { fileContentUrl } from './api'
import type { ProjectFile } from './api'

/** Where a preview is drawn: a row, a batch's filmstrip, the side panel or Quick Look. */
export type ThumbnailSize = 'row' | 'film' | 'panel' | 'stage'

type Previewed = Pick<
  ProjectFile,
  'attachment_id' | 'name' | 'content_type' | 'type_group' | 'size_bytes' | 'trashed_at'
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
  // The bytes of a file in the trash are not served: its kind shows until it is restored.
  const drawn = !failed && !file.trashed_at
  let content
  if (drawn && isImagePreview(file)) {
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
  } else if (drawn && isPdfPreview(file)) {
    content = <PdfPage file={file} size={size} onFail={() => setFailed(true)} />
  } else if (drawn && large(size) && isTextPreview(file)) {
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
// How many previews show each drawn page: a page pushed out of the cache is let go once none does.
const shownBy = new Map<string, number>()
const evicted = new Set<string>()
let running = 0
// In the order they asked; a preview that leaves before its turn gives it up.
const waiting = new Set<() => void>()

/** A turn to draw, two at a time. It is given up when `signal` aborts while waiting. */
function slot(signal: AbortSignal): Promise<() => void> {
  return new Promise((resolve, reject) => {
    const start = () => {
      signal.removeEventListener('abort', cancel)
      running += 1
      let released = false
      resolve(() => {
        if (released) return
        released = true
        running -= 1
        const next = waiting.values().next().value
        if (next) {
          waiting.delete(next)
          next()
        }
      })
    }
    const cancel = () => {
      waiting.delete(start)
      reject(signal.reason)
    }
    if (signal.aborted) return cancel()
    if (running < 2) return start()
    waiting.add(start)
    signal.addEventListener('abort', cancel, { once: true })
  })
}

function hold(url: string) {
  shownBy.set(url, (shownBy.get(url) ?? 0) + 1)
}

function letGo(url: string) {
  const count = (shownBy.get(url) ?? 1) - 1
  if (count > 0) return void shownBy.set(url, count)
  shownBy.delete(url)
  if (evicted.delete(url)) URL.revokeObjectURL(url)
}

// In the app, what is not on screen goes with the rest of what was read.
onForget(() => (!isAway() || !mayShow(roundNow())) && evict(0))

function remember(key: string, url: string) {
  pdfCache.set(key, url)
  evict(MAX_CACHED)
}

/** Forgets the oldest pages past so many. */
function evict(most: number) {
  for (const [oldest, old] of pdfCache) {
    if (pdfCache.size <= most) break
    pdfCache.delete(oldest)
    // A page still on screen keeps its address until the last preview showing it goes.
    if (shownBy.has(old)) evicted.add(old)
    else URL.revokeObjectURL(old)
  }
}

/** One drawing of a first page, shared by every preview of the same file and size. */
interface Drawing {
  url: Promise<string>
  controller: AbortController
  waiters: number
}
const drawings = new Map<string, Drawing>()

function draw(key: string, file: Previewed, width: number): Drawing {
  const existing = drawings.get(key)
  if (existing) return existing
  const controller = new AbortController()
  const run = async () => {
    const release = await slot(controller.signal)
    // The document is let go as soon as its first page is drawn, or when nobody waits.
    const opened = new AbortController()
    controller.signal.addEventListener('abort', () => opened.abort(), { once: true })
    try {
      const { loadPdf, drawPdfPage } = await import('@/features/pages/editor/renderPdfThumbnail')
      const pdf = await loadPdf(fileContentUrl(file), opened.signal)
      const canvas = await drawPdfPage(pdf, 1, width, opened.signal, () => {})
      const blob = await new Promise<Blob | null>((resolve) =>
        canvas.toBlob(resolve, 'image/webp', 0.86),
      )
      controller.signal.throwIfAborted()
      if (!blob) throw new Error('empty page')
      const url = URL.createObjectURL(blob)
      remember(key, url)
      return url
    } finally {
      opened.abort()
      release()
    }
  }
  const drawing: Drawing = {
    url: run().finally(() => {
      if (drawings.get(key) === drawing) drawings.delete(key)
    }),
    controller,
    waiters: 0,
  }
  // Nobody may be waiting by the time it fails: that is not an unhandled error.
  drawing.url.catch(() => {})
  drawings.set(key, drawing)
  return drawing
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
    let shown: string | null = null
    let gone = false
    const show = (url: string) => {
      hold(url)
      shown = url
      setSrc(url)
    }
    const cached = pdfCache.get(key)
    if (cached) show(cached)
    let drawing: Drawing | null = null
    // Only what scrolls into view is drawn.
    const observer = new IntersectionObserver(
      (entries) => {
        if (!entries.some((entry) => entry.isIntersecting)) return
        observer.disconnect()
        drawing = draw(
          key,
          file,
          (large(size) ? 900 : 120) * Math.min(window.devicePixelRatio || 1, 2),
        )
        drawing.waiters += 1
        drawing.url.then(
          (url) => {
            if (!gone) show(url)
          },
          () => {
            if (!gone) fail.current()
          },
        )
      },
      { rootMargin: '200px' },
    )
    if (!cached && host.current) observer.observe(host.current)
    return () => {
      gone = true
      observer.disconnect()
      if (drawing) {
        drawing.waiters -= 1
        // The last preview waiting for a page that is not drawn yet calls it off.
        if (!drawing.waiters && drawings.get(key) === drawing) {
          drawings.delete(key)
          drawing.controller.abort()
        }
      }
      if (shown) letGo(shown)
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
