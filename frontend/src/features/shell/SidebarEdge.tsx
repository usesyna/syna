import { useEffect, useRef } from 'react'

// Resting at the edge opens the sidebar; passing by on the way to the browser does not.
const INTENT_MS = 140

/**
 * A strip along the left edge of the window that reveals the collapsed sidebar
 * once the pointer rests on it. Never for a touch.
 */
export function SidebarEdge({ onReach }: { onReach: () => void }) {
  const timer = useRef<ReturnType<typeof setTimeout> | undefined>(undefined)
  useEffect(() => () => clearTimeout(timer.current), [])
  return (
    <div
      aria-hidden
      onPointerEnter={(event) => {
        if (event.pointerType === 'touch') return
        clearTimeout(timer.current)
        timer.current = setTimeout(onReach, INTENT_MS)
      }}
      onPointerLeave={() => clearTimeout(timer.current)}
      className="fixed inset-y-0 left-0 z-(--z-float) w-(--shell-gap) pointer-coarse:hidden"
    />
  )
}
