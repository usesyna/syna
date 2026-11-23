import { useEffect } from 'react'

export type HistoryDirection = 'undo' | 'redo'
type ShortcutAction = { at: number; run: () => void }

let order = 0
export const historyOrder = () => ++order

export function historyDirection(
  event: Pick<KeyboardEvent, 'key' | 'ctrlKey' | 'metaKey' | 'shiftKey' | 'altKey' | 'isComposing'>,
): HistoryDirection | null {
  if (event.isComposing || event.altKey || !(event.ctrlKey || event.metaKey)) return null
  const key = event.key.toLowerCase()
  if (key === 'z') return event.shiftKey ? 'redo' : 'undo'
  if (key === 'y' && !event.shiftKey) return 'redo'
  return null
}

type Registration = {
  scope: string
  fallback: boolean
  action: (direction: HistoryDirection) => ShortcutAction | null
}
const registrations = new Set<Registration>()

function onKeyDown(event: KeyboardEvent) {
  if (event.defaultPrevented) return
  const direction = historyDirection(event)
  if (!direction || !(event.target instanceof Element)) return
  const target = event.target
  const editable = target.closest('[contenteditable]')
  const focused = document.activeElement?.closest('[contenteditable]')
  const control = 'input, select, textarea, [role="textbox"]'
  if (
    (editable && editable.getAttribute('contenteditable') !== 'false') ||
    (focused && focused.getAttribute('contenteditable') !== 'false') ||
    target.closest(control) ||
    document.activeElement?.closest(control) ||
    document.querySelector(
      'dialog[open], [role="dialog"]:not(dialog):not([data-state="closed"]):not([hidden]):not([aria-hidden="true"]), ' +
        '[role="alertdialog"]:not([data-state="closed"]):not([hidden]):not([aria-hidden="true"])',
    )
  )
    return
  const scope = target.closest('[data-undo-scope]')?.getAttribute('data-undo-scope')
  let chosen: ShortcutAction | null = null
  for (const registration of registrations) {
    if (scope ? scope !== registration.scope : !registration.fallback) continue
    const action = registration.action(direction)
    if (action && (!chosen || action.at > chosen.at)) chosen = action
  }
  if (chosen) {
    event.preventDefault()
    chosen.run()
  }
}

export function useHistoryShortcut(
  scope: string,
  action: Registration['action'],
  { enabled = true, fallback = false } = {},
) {
  useEffect(() => {
    if (!enabled) return
    const registration = { scope, action, fallback }
    if (!registrations.size) window.addEventListener('keydown', onKeyDown)
    registrations.add(registration)
    return () => {
      registrations.delete(registration)
      if (!registrations.size) window.removeEventListener('keydown', onKeyDown)
    }
  }, [scope, action, enabled, fallback])
}
