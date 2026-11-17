/*
 * The quick capture dialog opens from the keyboard shortcut and from the palette, both outside
 * the component that hosts it.
 */
const OPEN = 'syna:capture-open'

export function openQuickCapture(): void {
  window.dispatchEvent(new Event(OPEN))
}

export function onOpenQuickCapture(listener: () => void): () => void {
  window.addEventListener(OPEN, listener)
  return () => window.removeEventListener(OPEN, listener)
}

/** ⌘⇧K or Ctrl+Shift+K, anywhere in the app. Matched by place on the keyboard, for any layout. */
export function isCaptureShortcut(event: KeyboardEvent): boolean {
  return (
    (event.metaKey || event.ctrlKey) &&
    event.shiftKey &&
    !event.altKey &&
    (event.code === 'KeyK' || event.key.toLowerCase() === 'k')
  )
}
