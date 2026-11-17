import { useEffect, useRef } from 'react'

/** True while the person types in a field, where single-key shortcuts must not fire. */
export function isTyping(target: EventTarget | null): boolean {
  if (!(target instanceof HTMLElement)) return false
  return (
    target.isContentEditable ||
    ['INPUT', 'TEXTAREA', 'SELECT'].includes(target.tagName) ||
    target.closest('[role="menu"], [role="listbox"]') !== null
  )
}

/** True while a dialog or a menu is open above the page: it owns the keyboard then. */
export function hasOpenLayer(): boolean {
  return (
    document.querySelector(
      '[role="dialog"][data-state="open"]:not([data-memory-sheet]), [role="alertdialog"][data-state="open"], [role="menu"][data-state="open"]',
    ) !== null
  )
}

/**
 * Single-key shortcuts of a view, such as "n" or "?". Ignored while typing, with
 * a modifier held, or while a dialog or menu is open.
 */
export function useShortcuts(
  handlers: Record<string, (event: KeyboardEvent) => void>,
  enabled = true,
) {
  const latest = useRef(handlers)
  useEffect(() => {
    latest.current = handlers
  })
  useEffect(() => {
    if (!enabled) return
    function onKeyDown(event: KeyboardEvent) {
      if (event.metaKey || event.ctrlKey || event.altKey || event.defaultPrevented) return
      if (event.key !== 'Escape' && isTyping(event.target)) return
      if (hasOpenLayer()) return
      const handler = latest.current[event.key]
      if (!handler) return
      event.preventDefault()
      handler(event)
    }
    document.addEventListener('keydown', onKeyDown)
    return () => document.removeEventListener('keydown', onKeyDown)
  }, [enabled])
}
