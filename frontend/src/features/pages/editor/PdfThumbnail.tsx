import { useEffect, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { FileKindIcon } from '@/features/files/FileKindIcon'

export function PdfThumbnail({
  url,
  onPageCount,
}: {
  url: string
  onPageCount: (count: number) => void
}) {
  const { t } = useTranslation('pages')
  const region = useRef<HTMLSpanElement>(null)
  const canvas = useRef<HTMLCanvasElement>(null)
  const [state, setState] = useState<'pending' | 'ready' | 'failed'>('pending')

  useEffect(() => {
    const controller = new AbortController()
    const observer = new IntersectionObserver((entries) => {
      const target = canvas.current
      if (controller.signal.aborted || !target || !entries.some((entry) => entry.isIntersecting)) {
        return
      }
      observer.disconnect()
      void import('./renderPdfThumbnail')
        .then(({ drawPdfThumbnail }) =>
          drawPdfThumbnail(url, target, controller.signal, onPageCount),
        )
        .then(() => {
          if (!controller.signal.aborted) setState('ready')
        })
        .catch(() => {
          if (!controller.signal.aborted) setState('failed')
        })
    })
    if (region.current) observer.observe(region.current)
    return () => {
      observer.disconnect()
      controller.abort()
    }
  }, [url, onPageCount])

  if (state === 'failed') return <FileBadge kind="pdf" />

  return (
    <span
      ref={region}
      className="flex h-24 w-16 shrink-0 items-center justify-center rounded-sm bg-secondary-soft p-1 @xs/file:w-20"
    >
      <canvas
        ref={canvas}
        hidden={state !== 'ready'}
        role="img"
        aria-label={t('file.thumbnail')}
        className="max-h-full max-w-full rounded-xs"
      />
      {state === 'pending' && <FileKindIcon kind="pdf" className="size-5 text-secondary-text" />}
    </span>
  )
}

export function FileBadge({ kind }: { kind: Parameters<typeof FileKindIcon>[0]['kind'] }) {
  return (
    <span className="grid size-9 shrink-0 place-items-center rounded-sm bg-secondary-soft">
      <FileKindIcon kind={kind} className="size-4.5 text-secondary-text" />
    </span>
  )
}
