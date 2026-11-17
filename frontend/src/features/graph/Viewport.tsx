import { Maximize2, Minus, Plus } from 'lucide-react'
import { useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react'
import type { KeyboardEvent, PointerEvent, ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { IconButton } from '@/components/ui/Button'
import { cn } from '@/lib/cn'

export interface Bounds {
  x: number
  y: number
  width: number
  height: number
}

interface Transform {
  x: number
  y: number
  k: number
}

const MIN_ZOOM = 0.15
const MAX_ZOOM = 3.2
const FIT_PADDING = 48

export interface ViewApi {
  k: number
  toScreen: (x: number, y: number) => { x: number; y: number }
}

interface ViewportProps {
  label: string
  bounds: Bounds
  /** The view fits itself to the bounds again whenever this changes: a new scene. */
  fitKey: string
  children: (view: ViewApi) => ReactNode
  /** Keys the viewport does not use itself, such as the arrows and Enter. */
  onKeyDown?: (event: KeyboardEvent) => void
  onBackgroundClick?: () => void
  className?: string
  /** Something floating over the corner of the canvas, such as a legend. */
  /** More controls, in the group of the zoom buttons, such as the legend. */
  controls?: ReactNode
  /** The least zoom a fit may choose, so that labels stay readable. */
  minFitZoom?: number
  overlay?: (view: ViewApi) => ReactNode
  /** Takes the keyboard when it appears, as after moving to another scene with a key. */
  autoFocus?: boolean
}

/**
 * A pannable, zoomable surface for a drawing in its own units. Drag the background to pan,
 * wheel or pinch-scroll to zoom around the pointer, `+`, `-` and `0` from the keyboard, and the
 * buttons for the same. It fits the drawing on screen when the scene changes.
 */
export function Viewport({
  label,
  bounds,
  fitKey,
  children,
  onKeyDown,
  onBackgroundClick,
  className,
  overlay,
  controls,
  minFitZoom = MIN_ZOOM,
  autoFocus = false,
}: ViewportProps) {
  const { t } = useTranslation('graph')
  const host = useRef<HTMLDivElement>(null)
  const [size, setSize] = useState({ width: 800, height: 600 })
  const [view, setView] = useState<Transform>({ x: 0, y: 0, k: 1 })
  const drag = useRef<{ x: number; y: number; moved: boolean } | null>(null)
  const focusOnMount = useRef(autoFocus)

  useEffect(() => {
    if (focusOnMount.current) host.current?.focus({ preventScroll: true })
  }, [])

  useLayoutEffect(() => {
    const element = host.current
    if (!element) return
    const measure = () => setSize({ width: element.clientWidth, height: element.clientHeight })
    measure()
    const observer = new ResizeObserver(measure)
    observer.observe(element)
    return () => observer.disconnect()
  }, [])

  const fit = useCallback(() => {
    // The drawing with 48px around it, never so small that its labels can't be read.
    const k = Math.min(
      (size.width - 2 * FIT_PADDING) / Math.max(bounds.width, 1),
      (size.height - 2 * FIT_PADDING) / Math.max(bounds.height, 1),
      1.25,
    )
    const scale = Math.max(minFitZoom, k)
    setView({
      k: scale,
      x: size.width / 2 - (bounds.x + bounds.width / 2) * scale,
      y: size.height / 2 - (bounds.y + bounds.height / 2) * scale,
    })
  }, [bounds, size, minFitZoom])

  // A new scene is fitted once; resizing the window afterwards keeps the person's own view.
  const fitted = useRef('')
  useLayoutEffect(() => {
    if (fitted.current === fitKey || size.width === 0) return
    fitted.current = fitKey
    fit()
  }, [fitKey, fit, size.width])

  const zoomAt = useCallback(
    (factor: number, around = { x: size.width / 2, y: size.height / 2 }) =>
      setView((current) => {
        const k = Math.min(MAX_ZOOM, Math.max(MIN_ZOOM, current.k * factor))
        const ratio = k / current.k
        return {
          k,
          x: around.x - (around.x - current.x) * ratio,
          y: around.y - (around.y - current.y) * ratio,
        }
      }),
    [size],
  )

  useEffect(() => {
    const element = host.current
    if (!element) return
    function onWheel(event: WheelEvent) {
      event.preventDefault()
      const box = element!.getBoundingClientRect()
      const factor = Math.exp(-event.deltaY * (event.ctrlKey ? 0.01 : 0.0016))
      zoomAt(factor, { x: event.clientX - box.left, y: event.clientY - box.top })
    }
    element.addEventListener('wheel', onWheel, { passive: false })
    return () => element.removeEventListener('wheel', onWheel)
  }, [zoomAt])

  function onPointerDown(event: PointerEvent) {
    if (event.button !== 0 || event.target !== event.currentTarget) return
    drag.current = { x: event.clientX, y: event.clientY, moved: false }
    event.currentTarget.setPointerCapture(event.pointerId)
  }
  function onPointerMove(event: PointerEvent) {
    const start = drag.current
    if (!start) return
    const dx = event.clientX - start.x
    const dy = event.clientY - start.y
    if (!start.moved && Math.hypot(dx, dy) < 4) return
    start.moved = true
    start.x = event.clientX
    start.y = event.clientY
    setView((current) => ({ ...current, x: current.x + dx, y: current.y + dy }))
  }
  function onPointerUp(event: PointerEvent) {
    const start = drag.current
    drag.current = null
    if (start && !start.moved && event.target === event.currentTarget) onBackgroundClick?.()
  }

  function handleKey(event: KeyboardEvent) {
    if (event.key === '+' || event.key === '=') zoomAt(1.25)
    else if (event.key === '-') zoomAt(0.8)
    else if (event.key === '0') fit()
    else onKeyDown?.(event)
  }

  const api: ViewApi = {
    k: view.k,
    toScreen: (x, y) => ({ x: x * view.k + view.x, y: y * view.k + view.y }),
  }

  return (
    <div
      ref={host}
      role="application"
      aria-label={label}
      aria-roledescription={t('canvas.role')}
      tabIndex={0}
      onKeyDown={handleKey}
      onPointerDown={onPointerDown}
      onPointerMove={onPointerMove}
      onPointerUp={onPointerUp}
      className={cn(
        'group/canvas relative min-h-0 flex-1 cursor-grab touch-none overflow-hidden outline-none active:cursor-grabbing',
        'focus-visible:shadow-[inset_0_0_0_2px_var(--color-focus)]',
        className,
      )}
    >
      <svg width={size.width} height={size.height} className="pointer-events-none absolute inset-0">
        <g
          style={{ transform: `translate(${view.x}px, ${view.y}px) scale(${view.k})` }}
          className="pointer-events-auto"
        >
          {children(api)}
        </g>
      </svg>
      {overlay?.(api)}
      <div
        className="glass absolute right-3 bottom-3 flex flex-col gap-0.5 rounded-lg p-1"
        onPointerDown={(event) => event.stopPropagation()}
      >
        {controls}
        <IconButton
          label={t('canvas.zoomIn')}
          icon={<Plus aria-hidden />}
          onClick={() => zoomAt(1.25)}
        />
        <IconButton
          label={t('canvas.zoomOut')}
          icon={<Minus aria-hidden />}
          onClick={() => zoomAt(0.8)}
        />
        <IconButton label={t('canvas.fit')} icon={<Maximize2 aria-hidden />} onClick={fit} />
      </div>
    </div>
  )
}
