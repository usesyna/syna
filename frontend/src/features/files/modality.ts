// Whether the last thing the person did was a key press rather than a click or
// a tap. Focus moved by code (a dialog opening on its drop zone) shows its ring
// only when the person is on the keyboard, the way :focus-visible would for
// focus they moved themselves.
let keyboard = false

if (typeof window !== 'undefined') {
  window.addEventListener('keydown', () => (keyboard = true), true)
  window.addEventListener('pointerdown', () => (keyboard = false), true)
}

export function lastInputWasKeyboard(): boolean {
  return keyboard
}

/** The focus ring of a drop zone: drawn instead of its dashed edge, never around it. */
export const dropZoneFocus =
  'focus-visible:border-transparent focus-visible:shadow-focus focus-visible:outline-none'
