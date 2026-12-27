const NO_KEYBOARD = /^(button|checkbox|color|file|image|radio|range|reset|submit)$/

/** Whether focus on this element brings the keyboard of a touch screen up. */
export function takesText(element: Element | null): boolean {
  if (element instanceof HTMLInputElement) return !NO_KEYBOARD.test(element.type)
  return (
    element instanceof HTMLTextAreaElement ||
    (element instanceof HTMLElement && element.isContentEditable)
  )
}
