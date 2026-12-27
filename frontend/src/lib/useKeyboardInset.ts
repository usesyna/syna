import { useEffect } from 'react'
import { takesText } from './takesText'
import { TOUCH, useMediaQuery } from './useMediaQuery'

/** Brings the line being written into what is left of the page. */
function showCaret() {
  const field = document.activeElement
  const node =
    field instanceof HTMLElement && field.isContentEditable ? getSelection()?.focusNode : field
  const element = node instanceof Element ? node : node?.parentElement
  element?.scrollIntoView({ block: 'nearest' })
}

/**
 * Keeps the app above a keyboard that lies over the page, as on an iPhone and an iPad: what it
 * covers is in `--keyboard`, and the frame, the sheets and the dialogs end where it begins.
 * Where the keyboard shortens the page by itself there is nothing to do, and it stays at zero.
 */
export function useKeyboardInset() {
  const touch = useMediaQuery(TOUCH)
  useEffect(() => {
    const viewport = window.visualViewport
    if (!touch || !viewport) return
    const root = document.documentElement
    let last = 0
    const place = () => {
      // Pinched in, the visible part says nothing about the keyboard.
      if (Math.abs(viewport.scale - 1) > 0.01) return
      const covered = takesText(document.activeElement)
        ? Math.max(0, Math.round(window.innerHeight - viewport.height))
        : 0
      // The browser moves the page to show the field: the app makes the room itself.
      if (covered && (viewport.offsetTop || window.scrollY)) window.scrollTo(0, 0)
      if (covered === last) return
      last = covered
      root.style.setProperty('--keyboard', `${covered}px`)
      if (covered) requestAnimationFrame(showCaret)
    }
    const later = () => requestAnimationFrame(place)
    viewport.addEventListener('resize', place)
    viewport.addEventListener('scroll', place)
    document.addEventListener('focusin', place)
    document.addEventListener('focusout', later)
    return () => {
      viewport.removeEventListener('resize', place)
      viewport.removeEventListener('scroll', place)
      document.removeEventListener('focusin', place)
      document.removeEventListener('focusout', later)
      root.style.removeProperty('--keyboard')
    }
  }, [touch])
}
