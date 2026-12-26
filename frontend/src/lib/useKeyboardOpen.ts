import { useEffect, useState } from 'react'
import { TOUCH, useMediaQuery } from './useMediaQuery'

// More than the bars a browser hides while scrolling, less than any keyboard.
const KEYBOARD_HEIGHT = 140
// A phone that turns reports its new size in steps.
const TURN_MS = 500

const NO_KEYBOARD = /^(button|checkbox|color|file|image|radio|range|reset|submit)$/

/** Whether focus on this element brings the keyboard up. */
function takesText(element: Element | null): boolean {
  if (element instanceof HTMLInputElement) return !NO_KEYBOARD.test(element.type)
  return (
    element instanceof HTMLTextAreaElement ||
    (element instanceof HTMLElement && element.isContentEditable)
  )
}

/**
 * Whether the on-screen keyboard is open. No browser says so everywhere: it is open while a
 * field has the focus and the visible part of the page is much shorter than it has been.
 */
export function useKeyboardOpen(): boolean {
  const touch = useMediaQuery(TOUCH)
  const [open, setOpen] = useState(false)
  useEffect(() => {
    if (!touch) return
    const viewport = window.visualViewport
    // Pinching in shortens the visible part too: the scale takes that out.
    const height = () => (viewport ? viewport.height * viewport.scale : window.innerHeight)
    let width = window.innerWidth
    let tallest = height()
    let turnedAt = -Infinity
    let isOpen = false
    // Turned with the keyboard open, its height is unknown: the shortest seen since then.
    let shortest: number | null = null
    // Most browsers lay the keyboard over the page: what it covers then says it all, also while
    // the phone turns. The others shorten the page itself, and only its past heights tell.
    let covers = false
    const update = () => {
      const now = height()
      const typing = takesText(document.activeElement)
      if (window.innerWidth !== width) {
        width = window.innerWidth
        turnedAt = performance.now()
        shortest = isOpen ? now : null
      }
      if (performance.now() - turnedAt < TURN_MS) {
        tallest = now
        if (shortest !== null) shortest = now
      }
      tallest = Math.max(tallest, now)
      if (shortest !== null) {
        shortest = Math.min(shortest, now)
        // The field was left, or the keyboard went away under it.
        if (!typing || now - shortest > KEYBOARD_HEIGHT) shortest = null
      }
      const covered = window.innerHeight - now > KEYBOARD_HEIGHT
      covers ||= typing && covered
      isOpen = typing && (covers ? covered : shortest !== null || tallest - now > KEYBOARD_HEIGHT)
      setOpen(isOpen)
    }
    // Focus moves in two steps: read it once it has landed.
    const later = () => requestAnimationFrame(update)
    const source: EventTarget = viewport ?? window
    source.addEventListener('resize', update)
    document.addEventListener('focusin', update)
    document.addEventListener('focusout', later)
    return () => {
      source.removeEventListener('resize', update)
      document.removeEventListener('focusin', update)
      document.removeEventListener('focusout', later)
      setOpen(false)
    }
  }, [touch])
  return open
}
