/**
 * Between "New page" and the new title appearing, a hidden field takes what is typed. The keys
 * then reach the title instead of the page behind it or a single-key shortcut. One page is
 * created at a time, so one field is enough.
 */
let held: { input: HTMLTextAreaElement; previous: Element | null } | null = null

function remove() {
  const current = held
  held = null
  current?.input.remove()
  return current
}

/** Starts taking the keys, until the new title takes them or focus moves elsewhere. */
export function holdEarlyTyping() {
  remove()
  const input = document.createElement('textarea')
  input.rows = 1
  input.autocomplete = 'off'
  input.spellcheck = false
  input.tabIndex = -1
  input.setAttribute('aria-hidden', 'true')
  // 16px keeps phones from zooming in on focus.
  input.style.cssText =
    'position:fixed;top:0;left:0;width:1px;height:1px;padding:0;border:0;opacity:0;pointer-events:none;font-size:16px'
  const entry = { input, previous: document.activeElement }
  input.addEventListener('blur', () => {
    // Leaving the window keeps the field: focus comes back to it with the window.
    if (held === entry && document.hasFocus()) remove()
  })
  held = entry
  document.body.append(input)
  input.focus({ preventScroll: true })
}

/**
 * What was typed for the new page: the title, and what followed an Enter for the body (null
 * without one). The field goes, so the title can take focus.
 */
export function takeEarlyTyping(): { title: string; body: string | null } {
  const text = remove()?.input.value ?? ''
  const enter = text.indexOf('\n')
  return enter < 0
    ? { title: text, body: null }
    : { title: text.slice(0, enter), body: text.slice(enter + 1) }
}

/** The page was not created: the keys go back where they were. */
export function dropEarlyTyping() {
  const current = remove()
  const previous = current?.previous
  if (
    current &&
    document.activeElement === document.body &&
    previous instanceof HTMLElement &&
    previous.isConnected
  ) {
    previous.focus()
  }
}
