import { useEffect, useRef } from 'react'
import { hasOpenLayer, isTyping } from '@/features/memories/keys'

/** What a key does: `true` when it was handled, so the browser's own action stops. */
export type KeyHandler = (event: KeyboardEvent) => boolean | void

/** Keys that work wherever the focus is on the page: search, help, lenses and Escape. */
const ANYWHERE = new Set(['/', '?', '1', '2', '3', '4', '5', 'Escape'])

/**
 * Whether the focus is on the files: the list, the panel beside it, or nowhere in particular.
 * Moving and acting on files waits for it, so that a key pressed on a button or in the shell
 * never lands on a file.
 */
function onFiles(target: EventTarget | null): boolean {
  if (!(target instanceof Element)) return true
  if (target === document.body || target === document.documentElement) return true
  return target.closest('[data-files-surface]') !== null
}

/**
 * The keyboard of the Files tab. Keys are named as `KeyboardEvent.key`, with
 * `Shift+` or `Mod+` (⌘ or Ctrl) in front when held. Nothing fires while the
 * person types in a field or while a dialog or menu owns the keyboard; the keys
 * that move and act on files fire only while the focus is on them.
 */
export function useFileKeys(handlers: Record<string, KeyHandler>, enabled = true) {
  const latest = useRef(handlers)
  useEffect(() => {
    latest.current = handlers
  })
  useEffect(() => {
    if (!enabled) return
    function onKeyDown(event: KeyboardEvent) {
      if (event.defaultPrevented || event.altKey || event.isComposing) return
      if (hasOpenLayer()) return
      const mod = event.metaKey || event.ctrlKey
      const key = event.key.length === 1 ? event.key.toLowerCase() : event.key
      const name = `${mod ? 'Mod+' : ''}${event.shiftKey && key.length > 1 ? 'Shift+' : ''}${key}`
      if (isTyping(event.target)) return
      if (!ANYWHERE.has(name) && !onFiles(event.target)) return
      if (mod && name !== 'Mod+a') return
      // Space and Enter on a button or a link press it.
      const control = (event.target as Element | null)?.closest?.(
        'button, a[href], [role="button"], [role="checkbox"], [role="radio"], [role="tab"]',
      )
      if (control && (name === ' ' || name === 'Enter')) return
      const handler = latest.current[name]
      if (handler && handler(event) !== false) event.preventDefault()
    }
    document.addEventListener('keydown', onKeyDown)
    return () => document.removeEventListener('keydown', onKeyDown)
  }, [enabled])
}
