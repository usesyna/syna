import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Skeleton } from '@/components/ui/Skeleton'
import { cn } from '@/lib/cn'
import { usePreviewUrl } from './api'
import type { Whiteboard } from './api'

/**
 * What a whiteboard looks like, small, beside its name: the stored preview, or a light
 * outline of the scene while the preview is pending. Nothing for an empty one.
 */
export function BoardThumbnail({ board }: { board: Whiteboard }) {
  const { t } = useTranslation('whiteboards')
  const previewUrl = usePreviewUrl(board)
  const src = board.has_preview ? previewUrl : `${previewUrl}&outline=true`
  const [shown, setShown] = useState<{ src: string; failed: boolean } | null>(null)
  const loaded = shown?.src === src
  if ((!board.has_preview && !board.preview_pending) || (loaded && shown.failed)) return null
  return (
    <span className="relative block h-10 w-16 shrink-0 overflow-hidden rounded-md border border-border bg-raised">
      {loaded ? null : <Skeleton className="absolute inset-0 h-auto rounded-none" />}
      <img
        src={src}
        alt={t(board.has_preview ? 'project.previewAlt' : 'project.outlineAlt', {
          title: board.title || t('untitled'),
        })}
        loading="lazy"
        onLoad={() => setShown({ src, failed: false })}
        onError={() => setShown({ src, failed: true })}
        className={cn(
          'h-full w-full object-contain p-1 transition-opacity duration-(--duration-base) ease-out motion-reduce:transition-none',
          // Drawn on white; shown the way the canvas shows it in the dark theme. The
          // blend drops the image's own background into the tile in both themes.
          'mix-blend-darken [[data-theme=dark]_&]:mix-blend-lighten [[data-theme=dark]_&]:hue-rotate-180 [[data-theme=dark]_&]:invert-[93%]',
          loaded ? (board.has_preview ? 'opacity-100' : 'opacity-40') : 'opacity-0',
        )}
      />
    </span>
  )
}
