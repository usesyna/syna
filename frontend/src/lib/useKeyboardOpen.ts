import { useEffect, useState } from 'react'
import { TOUCH, useMediaQuery } from './useMediaQuery'

// More than the bars a browser hides while scrolling, less than any keyboard.
const KEYBOARD_HEIGHT = 140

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
    const update = () => {
      if (window.innerWidth !== width) {
        width = window.innerWidth
        tallest = 0
      }
      tallest = Math.max(tallest, height())
      setOpen(takesText(document.activeElement) && tallest - height() > KEYBOARD_HEIGHT)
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
