import { useCallback, useEffect, useMemo, useRef } from 'react'
import type { MouseEvent, PointerEvent } from 'react'

const HOLD_MS = 450
// A finger is never quite still.
const SLACK = 10

/**
 * Handlers for an element whose actions open when a finger rests on it. Links, buttons and
 * fields inside keep what a long press does to them, and so does a dialog the element renders
 * elsewhere in the page; without `onLongPress` nothing changes.
 */
export function useLongPress(onLongPress: (() => void) | undefined) {
  const timer = useRef<ReturnType<typeof setTimeout> | undefined>(undefined)
  const start = useRef({ x: 0, y: 0 })
  const held = useRef(false)
  const cancel = useCallback(() => clearTimeout(timer.current), [])
  useEffect(() => cancel, [cancel])

  return useMemo(() => {
    if (!onLongPress) return {}
    return {
      onPointerDown(event: PointerEvent) {
        held.current = false
        cancel()
        if (!event.currentTarget.contains(event.target as Node)) return
        if (event.pointerType !== 'touch' || !event.isPrimary) return
        if ((event.target as Element).closest('a, button, input, textarea, audio, video, summary'))
          return
        start.current = { x: event.clientX, y: event.clientY }
        timer.current = setTimeout(() => {
          held.current = true
          swallowClick()
          onLongPress()
        }, HOLD_MS)
      },
      onPointerMove(event: PointerEvent) {
        const { x, y } = start.current
        if (Math.hypot(event.clientX - x, event.clientY - y) > SLACK) cancel()
      },
      onPointerUp: cancel,
      // The browser takes the finger over to scroll.
      onPointerCancel: cancel,
      onContextMenu(event: MouseEvent) {
        if (held.current && event.currentTarget.contains(event.target as Node))
          event.preventDefault()
      },
    }
  }, [onLongPress, cancel])
}

/** Lifting the finger can still click what has just opened under it: that click is dropped. */
function swallowClick() {
  const lift = new AbortController()
  const options = { capture: true, signal: lift.signal }
  const lifted = () => setTimeout(() => lift.abort(), 50)
  window.addEventListener(
    'click',
    (event) => {
      event.preventDefault()
      event.stopPropagation()
    },
    options,
  )
  window.addEventListener('pointerup', lifted, options)
  window.addEventListener('pointercancel', lifted, options)
  // The next touch is a tap of its own, however soon it comes.
  window.addEventListener('pointerdown', () => lift.abort(), options)
}
