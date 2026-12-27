import { Activity, createElement, useCallback, useState } from 'react'
import type { ReactNode, SyntheticEvent } from 'react'
import { createPortal } from 'react-dom'

/** An element that moves around the page with all it holds: text, caret and scroll. */
function createHost() {
  const element = document.createElement('div')
  element.className = 'contents'
  const scrolled = new Map<Element, number>()
  let focused: HTMLElement | null = null
  let touched: EventTarget | null = null
  let caret: Pick<Selection, 'anchorNode' | 'anchorOffset' | 'focusNode' | 'focusOffset'> | null =
    null
  const focus = (target: HTMLElement) => {
    target.focus({ preventScroll: true })
    // A field keeps its own caret, an editable text does not.
    if (caret?.anchorNode && caret.focusNode && target.contains(caret.anchorNode))
      getSelection()?.setBaseAndExtent(
        caret.anchorNode,
        caret.anchorOffset,
        caret.focusNode,
        caret.focusOffset,
      )
  }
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
    touch: ({ target }: SyntheticEvent) => void (touched = target),
    holds: (target: EventTarget | null) =>
      target instanceof Node && (element.contains(target) || target === touched),
    /** Called while still on the page. */
    leave() {
      const now = getSelection()
      const { anchorNode = null, anchorOffset = 0, focusNode = null, focusOffset = 0 } = now ?? {}
      caret = element.contains(anchorNode)
        ? { anchorNode, anchorOffset, focusNode, focusOffset }
        : null
    },
    place(slot: HTMLElement) {
      const last = focused
      slot.append(element)
      for (const [target, top] of scrolled) {
        if (element.contains(target)) target.scrollTop = top
        else scrolled.delete(target)
      }
      if (!last || !element.contains(last)) return
      // The person has gone on to something else meanwhile.
      if (document.activeElement && document.activeElement !== document.body) {
        focused = null
        return
      }
      focus(last)
      // A dialog that closes around it gives the focus back to what opened it.
      setTimeout(() => {
        if (element.contains(last) && document.activeElement !== last) focus(last)
      }, 30)
    },
  }
}

/**
 * Keeps `children` mounted while the place that shows them changes with the layout, such as a
 * panel that is a column on a wide screen and a sheet on a phone. Render `kept` once, always at
 * the same point, and give `place` to an empty element wherever they show. With `stays` they
 * remain mounted also while no place shows them, once they have had one; with `rests` they keep
 * their state then, and nothing of theirs runs: no timers, listeners or requests.
 */
export function useKept(children: ReactNode, stays = false, rests = false) {
  const [host] = useState(createHost)
  // Nothing is drawn before it has a place: what takes the focus as it opens finds it on the page.
  const [placed, setPlaced] = useState(false)
  const [drawn, setDrawn] = useState(false)
  if (drawn !== (placed || (drawn && stays))) setDrawn(!drawn)
  const place = useCallback(
    (slot: HTMLElement | null) => {
      if (slot) host.place(slot)
      else host.leave()
      setPlaced(slot !== null)
    },
    [host],
  )
  // What opens from them in a layer of its own, such as a menu, counts as theirs.
  const content = createElement(
    'div',
    { className: 'contents', onPointerDownCapture: host.touch, onFocusCapture: host.touch },
    createElement(Activity, { mode: rests && !placed ? 'hidden' : 'visible', children }),
  )
  return {
    kept: placed || (drawn && stays) ? createPortal(content, host.element) : null,
    place,
    /** Whether what was touched or focused is part of them. */
    holds: host.holds,
  }
}
