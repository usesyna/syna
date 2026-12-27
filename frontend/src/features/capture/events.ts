import type { CaptureStart } from '@/lib/server'

/*
 * The quick capture dialog opens from the keyboard shortcut and from the palette, both outside
 * the component that hosts it.
 */
const OPEN = 'syna:capture-open'

/** What to begin as soon as the dialog is there. Each time is another one. */
export interface Begin {
  what: CaptureStart
}

let waiting: Begin | null = null

export function openQuickCapture(): void {
  window.dispatchEvent(new Event(OPEN))
}

/** Opens it at the note, with the camera or already recording: the app was opened for this. */
export function beginCapture(what: CaptureStart): void {
  waiting = { what }
  openQuickCapture()
}

export function onOpenQuickCapture(listener: (begin: Begin | null) => void): () => void {
  const open = () => {
    const begin = waiting
    waiting = null
    listener(begin)
  }
  window.addEventListener(OPEN, open)
  // Asked before the dialog had a place, as when the app has just started.
  if (waiting) open()
  return () => window.removeEventListener(OPEN, open)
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
