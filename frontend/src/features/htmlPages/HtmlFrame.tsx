import { useEffect, useRef, useState } from 'react'
import { clampHeight } from '@/features/embeds/embedState'
import { cn } from '@/lib/cn'

const SANDBOX =
  'allow-scripts allow-popups allow-popups-to-escape-sandbox allow-forms allow-modals allow-downloads'

export const HTML_HEIGHT = { initial: 320, min: 160, max: 1200 }

export function htmlDocumentUrl(id: string, revision: number, site?: string) {
  const prefix = site ? `/api/v1/public/sites/${encodeURIComponent(site)}` : '/api/v1'
  return `${prefix}/html-pages/${encodeURIComponent(id)}/document?v=${revision}`
}

/** The document endpoint applies the sandbox even when opened directly. */
export function HtmlFrame({
  src,
  title,
  className,
  height,
  autoHeight = false,
}: {
  src: string
  title: string
  className?: string
  height?: number
  autoHeight?: boolean
}) {
  const frame = useRef<HTMLIFrameElement>(null)
  const [reported, setReported] = useState<{ src: string; height: number } | null>(null)
  useEffect(() => {
    if (!autoHeight) return
    function resize(event: MessageEvent) {
      if (
        event.origin !== 'null' ||
        event.source !== frame.current?.contentWindow ||
        event.data?.type !== 'syna-html-height'
      )
        return
      const height: unknown = event.data.height
      if (typeof height === 'number' && Number.isFinite(height)) {
        setReported({ src, height: clampHeight(height, HTML_HEIGHT.min, HTML_HEIGHT.max) })
      }
    }
    window.addEventListener('message', resize)
    return () => window.removeEventListener('message', resize)
  }, [autoHeight, src])

  const specified = height ? clampHeight(height, HTML_HEIGHT.min, HTML_HEIGHT.max) : undefined
  const measured = autoHeight
    ? reported?.src === src
      ? reported.height
      : HTML_HEIGHT.initial
    : undefined
  return (
    <iframe
      key={src}
      ref={frame}
      src={src}
      sandbox={SANDBOX}
      referrerPolicy="no-referrer"
      loading="lazy"
      title={title}
      className={cn('block w-full bg-raised', className)}
      style={{ height: measured ?? specified }}
    />
  )
}
