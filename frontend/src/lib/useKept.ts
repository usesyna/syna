import { useCallback, useState } from 'react'
import type { ReactNode } from 'react'
import { createPortal } from 'react-dom'

/** An element that moves around the page with all it holds: text, caret and scroll. */
function createHost() {
  const element = document.createElement('div')
  element.className = 'contents'
  const scrolled = new Map<Element, number>()
  let focused: HTMLElement | null = null
  element.addEventListener(
    'scroll',
    ({ target }) => target instanceof Element && scrolled.set(target, target.scrollTop),
    { capture: true, passive: true },
  )
  element.addEventListener('focusin', ({ target }) => (focused = target as HTMLElement))
  element.addEventListener('focusout', () =>
    // Taken off the page it loses the focus too, and that is what comes back.
    setTimeout(() => {
      if (element.isConnected && !element.contains(document.activeElement)) focused = null
    }),
  )
  return {
    element,
    place(slot: HTMLElement) {
      const last = focused
      slot.append(element)
      for (const [target, top] of scrolled) {
        if (element.contains(target)) target.scrollTop = top
        else scrolled.delete(target)
      }
      if (!last || !element.contains(last)) return
      last.focus({ preventScroll: true })
      // A dialog that closes around it gives the focus back to what opened it.
      setTimeout(() => {
        if (element.contains(last) && document.activeElement !== last)
          last.focus({ preventScroll: true })
      }, 30)
    },
  }
}

/**
 * Keeps `children` mounted while the place that shows them changes with the layout, such as a
 * panel that is a column on a wide screen and a sheet on a phone. Render `kept` once, always at
 * the same point, and give `place` to an empty element wherever they show.
 */
export function useKept(children: ReactNode) {
  const [host] = useState(createHost)
  // Nothing is drawn before it has a place: what takes the focus as it opens finds it on the page.
  const [placed, setPlaced] = useState(false)
  const place = useCallback(
    (slot: HTMLElement | null) => {
      if (slot) host.place(slot)
      setPlaced(slot !== null)
    },
    [host],
  )
  const holds = useCallback(
    (target: EventTarget | null) => target instanceof Node && host.element.contains(target),
    [host],
  )
  return { kept: placed ? createPortal(children, host.element) : null, place, holds }
}
