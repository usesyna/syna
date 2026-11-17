import { useCallback, useEffect, useRef, useState } from 'react'

// How far outside the sidebar the pointer may wander before it goes away.
const SLACK_PX = 12

/**
 * The sidebar of a collapsed shell floating over the page while the pointer
 * rests at the left edge of the window, and leaving when the pointer does.
 * Mouse and pen only: a touch never opens it, and nothing here moves focus.
 */
export function useSidebarPeek(enabled: boolean) {
  const [open, setOpen] = useState(false)
  const panel = useRef<HTMLElement | null>(null)
  if (!enabled && open) setOpen(false)

  useEffect(() => {
    if (!enabled || !open) return
    // A menu opened from the sidebar lives in a layer of its own: while it is
    // open the sidebar stays, and goes when the pointer leaves after it closed.
    const menuOpen = () => panel.current?.querySelector('[aria-haspopup][aria-expanded="true"]')
    const close = () => {
      if (!menuOpen()) setOpen(false)
    }
    const onMove = (event: globalThis.PointerEvent) => {
      const rect = panel.current?.getBoundingClientRect()
      if (!rect) return
      const near =
        event.clientX <= rect.right + SLACK_PX &&
        event.clientY >= rect.top - SLACK_PX &&
        event.clientY <= rect.bottom + SLACK_PX
      if (!near) close()
    }
    document.addEventListener('pointermove', onMove)
    document.documentElement.addEventListener('pointerleave', close)
    return () => {
      document.removeEventListener('pointermove', onMove)
      document.documentElement.removeEventListener('pointerleave', close)
    }
  }, [enabled, open])

  const reveal = useCallback(() => setOpen(true), [])
  return { peeking: enabled && open, panelRef: panel, reveal }
}
