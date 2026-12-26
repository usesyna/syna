/** The place of the keyboard in this half, kept while the other one has it. */
let last: HTMLElement | null = null

export function rememberFocus(): () => void {
  const onFocus = (event: FocusEvent) => {
    if (event.target instanceof HTMLElement && event.target.tagName !== 'IFRAME')
      last = event.target
  }
  document.addEventListener('focusin', onFocus)
  return () => document.removeEventListener('focusin', onFocus)
}

/** Brings the keyboard to this half: where it was, or to the page. */
export function focusHere(fresh = false): void {
  window.focus()
  const page = document.querySelector<HTMLElement>('[data-shell-sheet] main')
  if (!fresh && last?.isConnected && last !== document.body) {
    last.focus({ preventScroll: true })
    if (document.activeElement === last) return
  }
  page?.focus({ preventScroll: true })
}
