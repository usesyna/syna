import { useEffect } from 'react'
import { createEdgeIntent, EDGE_INTENT_MS } from './edgeIntent'

/**
 * Reveals the collapsed sidebar when the pointer comes near the left edge of the
 * window (see `edgeIntent`). The page is not covered: moves are read from the
 * document, and only a strip as thin as the shell's gap sits at the very edge.
 * Never for a touch; nothing moves focus.
 */
export function SidebarEdge({ onReach }: { onReach: () => void }) {
  useEffect(() => {
    const intent = createEdgeIntent()
    let timer: ReturnType<typeof setTimeout> | undefined
    const stop = () => {
      clearTimeout(timer)
      timer = undefined
    }
    const open = () => {
      stop()
      intent.reset()
      onReach()
    }
    const onMove = (event: PointerEvent) => {
      const decision = intent.move({
        x: event.clientX,
        t: event.timeStamp,
        buttons: event.buttons,
        pointerType: event.pointerType,
      })
      if (decision === 'open') return open()
      if (decision === 'idle') return stop()
      // Resting still sends no moves: check again once the delay has run out.
      timer ??= setTimeout(() => {
        timer = undefined
        if (intent.due(performance.now())) open()
      }, EDGE_INTENT_MS)
    }
    const onLeave = () => {
      stop()
      intent.reset()
    }
    document.addEventListener('pointermove', onMove, { capture: true, passive: true })
    document.documentElement.addEventListener('pointerleave', onLeave)
    return () => {
      stop()
      document.removeEventListener('pointermove', onMove, { capture: true })
      document.documentElement.removeEventListener('pointerleave', onLeave)
    }
  }, [onReach])
  return (
    <div
      aria-hidden
      className="fixed inset-y-0 left-0 z-(--z-float) w-(--shell-gap) pointer-coarse:hidden"
    />
  )
}
