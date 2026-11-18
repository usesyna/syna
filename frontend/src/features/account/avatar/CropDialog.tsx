import { ZoomIn, ZoomOut } from 'lucide-react'
import { useCallback, useRef, useState } from 'react'
import type { KeyboardEvent, PointerEvent } from 'react'
import { useTranslation } from 'react-i18next'
import { FormAlert } from '@/components/FormAlert'
import { Button } from '@/components/ui/Button'
import {
  Dialog,
  DialogBody,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
} from '@/components/ui/Dialog'
import { cn } from '@/lib/cn'
import { MAX_ZOOM, MIN_ZOOM, clampCrop, initialCrop, moveCrop, placement } from './crop'
import type { Crop, Size } from './crop'

interface CropDialogProps {
  image: HTMLImageElement
  saving: boolean
  problem: string | null
  onSave: (crop: Crop) => void
  onCancel: () => void
}

/** The width an element is laid out at, kept current as it changes. */
function useWidth() {
  const [width, setWidth] = useState(0)
  // A callback ref: the dialog's content mounts after the dialog itself.
  const ref = useCallback((element: HTMLElement | null) => {
    if (!element) return
    setWidth(element.clientWidth)
    const observer = new ResizeObserver(([entry]) => setWidth(entry?.contentRect.width ?? 0))
    observer.observe(element)
    return () => observer.disconnect()
  }, [])
  return [ref, width] as const
}

function Framed({
  src,
  image,
  crop,
  side,
}: {
  src: string
  image: Size
  crop: Crop
  side: number
}) {
  const shown = placement(image, crop, side)
  return (
    <img
      src={src}
      alt=""
      draggable={false}
      className="pointer-events-none absolute max-w-none select-none"
      style={{ width: shown.width, height: shown.height, left: shown.left, top: shown.top }}
    />
  )
}

/** The crop step: a square to drag the photo in, a zoom, and the result in a circle. */
export function CropDialog({ image, saving, problem, onSave, onCancel }: CropDialogProps) {
  const { t } = useTranslation('account')
  const { t: tCommon } = useTranslation()
  const size = { width: image.naturalWidth, height: image.naturalHeight }
  const [crop, setCrop] = useState(() => initialCrop(size))
  const [areaRef, side] = useWidth()
  const pointers = useRef(new Map<number, { x: number; y: number }>())
  const pinch = useRef<{ distance: number; zoom: number } | null>(null)

  function zoomTo(zoom: number) {
    setCrop((current) => clampCrop(size, { ...current, zoom }))
  }

  function spread(): number {
    const [a, b] = [...pointers.current.values()]
    return a && b ? Math.hypot(a.x - b.x, a.y - b.y) : 0
  }

  function onPointerDown(event: PointerEvent<HTMLDivElement>) {
    event.currentTarget.setPointerCapture(event.pointerId)
    pointers.current.set(event.pointerId, { x: event.clientX, y: event.clientY })
    if (pointers.current.size === 2) pinch.current = { distance: spread(), zoom: crop.zoom }
  }

  function onPointerMove(event: PointerEvent<HTMLDivElement>) {
    const previous = pointers.current.get(event.pointerId)
    if (!previous || !side) return
    pointers.current.set(event.pointerId, { x: event.clientX, y: event.clientY })
    if (pointers.current.size === 1) {
      const dx = event.clientX - previous.x
      const dy = event.clientY - previous.y
      setCrop((current) => moveCrop(size, current, dx, dy, side))
    } else if (pinch.current && pinch.current.distance > 0) {
      zoomTo((pinch.current.zoom * spread()) / pinch.current.distance)
    }
  }

  function onPointerEnd(event: PointerEvent<HTMLDivElement>) {
    pointers.current.delete(event.pointerId)
    pinch.current = null
  }

  function onKeyDown(event: KeyboardEvent<HTMLDivElement>) {
    const step = event.shiftKey ? 40 : 8
    const moves: Record<string, [number, number]> = {
      ArrowLeft: [-step, 0],
      ArrowRight: [step, 0],
      ArrowUp: [0, -step],
      ArrowDown: [0, step],
    }
    const move = moves[event.key]
    if (move && side) {
      event.preventDefault()
      setCrop((current) => moveCrop(size, current, move[0], move[1], side))
    } else if (event.key === '+' || event.key === '=') {
      event.preventDefault()
      zoomTo(crop.zoom + 0.25)
    } else if (event.key === '-') {
      event.preventDefault()
      zoomTo(crop.zoom - 0.25)
    }
  }

  return (
    <Dialog open onOpenChange={(open) => (open || saving ? undefined : onCancel())}>
      <DialogContent
        className="w-120"
        onOpenAutoFocus={(event) => {
          // The square first: the arrow keys move the photo at once.
          event.preventDefault()
          const content = event.currentTarget as HTMLElement | null
          content?.querySelector<HTMLElement>('[role="group"]')?.focus()
        }}
      >
        <DialogHeader title={t('photo.crop.title')} />
        <DialogBody className="space-y-4">
          <DialogDescription className="text-sm text-fg-subtle">
            {t('photo.crop.hint')}
          </DialogDescription>
          <div className="flex flex-wrap items-start justify-center gap-x-6 gap-y-4">
            <div className="grid w-full max-w-72 gap-3">
              <div
                ref={areaRef}
                role="group"
                tabIndex={0}
                aria-label={t('photo.crop.area')}
                onPointerDown={onPointerDown}
                onPointerMove={onPointerMove}
                onPointerUp={onPointerEnd}
                onPointerCancel={onPointerEnd}
                onWheel={(event) => zoomTo(crop.zoom * Math.exp(-event.deltaY / 400))}
                onKeyDown={onKeyDown}
                className={cn(
                  'relative aspect-square w-full cursor-grab touch-none overflow-hidden rounded-lg bg-muted select-none active:cursor-grabbing',
                  'focus-visible:shadow-focus focus-visible:outline-none',
                )}
              >
                {side ? <Framed src={image.src} image={size} crop={crop} side={side} /> : null}
                {/* The circle people will see; what falls outside it is dimmed. */}
                <div
                  aria-hidden
                  className="pointer-events-none absolute inset-0 rounded-full shadow-[0_0_0_100vmax_rgb(0_0_0/0.5),inset_0_0_0_1px_rgb(255_255_255/0.7)]"
                />
              </div>
              <label className="flex items-center gap-2 text-fg-subtle">
                <ZoomOut aria-hidden className="size-4 shrink-0" />
                <span className="sr-only">{t('photo.crop.zoom')}</span>
                <input
                  type="range"
                  min={MIN_ZOOM}
                  max={MAX_ZOOM}
                  step={0.01}
                  value={crop.zoom}
                  onChange={(event) => zoomTo(Number(event.target.value))}
                  className="h-6 min-w-0 flex-1"
                />
                <ZoomIn aria-hidden className="size-4 shrink-0" />
              </label>
            </div>
            <figure className="grid justify-items-center gap-3">
              <div className="flex items-end gap-3">
                {[64, 32, 24].map((preview) => (
                  <div
                    key={preview}
                    className="relative shrink-0 overflow-hidden rounded-full bg-muted shadow-[inset_0_1px_0_var(--glass-rim)]"
                    style={{ width: preview, height: preview }}
                  >
                    <Framed src={image.src} image={size} crop={crop} side={preview} />
                  </div>
                ))}
              </div>
              <figcaption className="text-xs text-fg-subtle">{t('photo.crop.preview')}</figcaption>
            </figure>
          </div>
          {problem ? <FormAlert>{problem}</FormAlert> : null}
        </DialogBody>
        <DialogFooter>
          <Button variant="ghost" onClick={onCancel} disabled={saving}>
            {tCommon('ui.cancel')}
          </Button>
          <Button variant="primary" loading={saving} onClick={() => onSave(crop)}>
            {t('photo.crop.save')}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
