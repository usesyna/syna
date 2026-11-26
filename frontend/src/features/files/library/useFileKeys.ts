import { useEffect, useRef } from 'react'
import { hasOpenLayer, isTyping } from '@/features/memories/keys'

/** What a key does: `true` when it was handled, so the browser's own action stops. */
export type KeyHandler = (event: KeyboardEvent) => boolean | void

/**
 * The keyboard of the Files tab. Keys are named as `KeyboardEvent.key`, with
 * `Shift+` or `Mod+` (⌘ or Ctrl) in front when held. Nothing fires while the
 * person types in a field or while a dialog or menu owns the keyboard, except
 * Escape and the arrows that leave the search field.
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
      const typing = isTyping(event.target)
      if (typing) {
        const field = event.target as HTMLElement
        const search = field.closest('[data-files-search]')
        // From the search field: ↓ and Enter go to the results, Escape leaves it.
        if (!search || !['ArrowDown', 'Enter', 'Escape'].includes(name)) return
        const handler = latest.current[`search:${name}`]
        if (handler?.(event)) event.preventDefault()
        return
      }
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
