/**
 * Between "New page" and the new title appearing, what is typed is kept for that title. The
 * keys then reach the title instead of the page behind it or a single-key shortcut. A hidden
 * field takes them, so a phone opens its keyboard; when a menu closing takes focus back, the
 * keys are still caught on their way. Each creation holds its own text: only the page it made
 * takes it, and a later creation starts afresh.
 */
interface Held {
  token: number
  input: HTMLTextAreaElement
  previous: Element | null
  stop: () => void
}

let held: Held | null = null
let tokens = 0
// However slow the creation, keys are not kept from the page for longer than this.
const LONGEST_MS = 30_000
// Once the page exists, its title takes the keys at once or never.
const AFTER_CREATED_MS = 3_000

function editable(target: EventTarget | null): boolean {
  return (
    target instanceof HTMLElement &&
    (target.isContentEditable || target.closest('input, textarea, select') !== null)
  )
}

function remove(token?: number): Held | null {
  const current = held
  if (!current || (token !== undefined && current.token !== token)) return null
  held = null
  current.stop()
  return current
}

/**
 * Starts keeping the keys for the page about to be created; returns what names this creation.
 * `reclaim` is for a dialog that closes as creation starts: whatever it hands focus back to, the
 * keys stay here and the field takes focus again once it has.
 */
export function holdEarlyTyping({ reclaim = false }: { reclaim?: boolean } = {}): number {
  remove()
  let reclaiming = reclaim
  const token = ++tokens
  const input = document.createElement('textarea')
  input.rows = 1
  input.autocomplete = 'off'
  input.spellcheck = false
  input.tabIndex = -1
  input.setAttribute('aria-hidden', 'true')
  // 16px keeps phones from zooming in on focus.
  input.style.cssText =
    'position:fixed;top:0;left:0;width:1px;height:1px;padding:0;border:0;opacity:0;pointer-events:none;font-size:16px'
  // Focus moved to something else that takes text: the person is typing there now.
  const onFocus = (event: FocusEvent) => {
    if (!reclaiming && event.target !== input && editable(event.target)) remove(token)
  }
  // A click or Tab is the person going somewhere else: the keys are theirs again.
  const onPointer = () => remove(token)
  // Focus went back to a button or the page (a menu closing): the keys still come here.
  const onKey = (event: KeyboardEvent) => {
    if (document.activeElement === input) return
    if (event.key === 'Tab' && !reclaiming) {
      remove(token)
      return
    }
    if (!reclaiming && editable(document.activeElement)) return
    if (event.ctrlKey || event.metaKey || event.altKey || event.isComposing) return
    if (event.key.length === 1) input.value += event.key
    else if (event.key === 'Enter') input.value += '\n'
    else if (event.key === 'Backspace') input.value = input.value.slice(0, -1)
    else return
    event.preventDefault()
    event.stopPropagation()
  }
  document.addEventListener('focusin', onFocus, true)
  window.addEventListener('keydown', onKey, true)
  window.addEventListener('pointerdown', onPointer, true)
  const expiry = setTimeout(() => remove(token), LONGEST_MS)
  if (reclaim) {
    // After the dialog has drawn its last frame and handed focus back.
    requestAnimationFrame(() =>
      setTimeout(() => {
        reclaiming = false
        if (held?.token === token) input.focus({ preventScroll: true })
      }),
    )
  }
  held = {
    token,
    input,
    previous: document.activeElement,
    stop: () => {
      clearTimeout(expiry)
      document.removeEventListener('focusin', onFocus, true)
      window.removeEventListener('keydown', onKey, true)
      window.removeEventListener('pointerdown', onPointer, true)
      input.remove()
    },
  }
  document.body.append(input)
  input.focus({ preventScroll: true })
  return token
}

/**
 * What was typed for the page this creation made: the title, and what followed an Enter for
 * the body (null without one). Another creation's text is left alone.
 */
export function takeEarlyTyping(token: number | undefined): {
  title: string
  body: string | null
} {
  const text = token === undefined ? '' : (remove(token)?.input.value ?? '')
  const enter = text.indexOf('\n')
  return enter < 0
    ? { title: text, body: null }
    : { title: text.slice(0, enter), body: text.slice(enter + 1) }
}

/** Whether another creation is holding the keys: a title that is not its own leaves them. */
export function heldForAnother(token: number | undefined): boolean {
  return held !== null && held.token !== token
}

/** The page was created: its title takes the keys soon, or they go back to the page. */
export function createdEarlyTyping(token: number) {
  setTimeout(() => remove(token), AFTER_CREATED_MS)
}

/** Whatever is held goes, wherever focus is. */
export function releaseEarlyTyping() {
  remove()
}

/** This creation failed: its keys go back where they were. */
export function dropEarlyTyping(token: number) {
  const current = remove(token)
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
