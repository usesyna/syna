/*
 * The living block dialog opens from the slash menu, inside the editor, and
 * from the command palette, outside it. Both go through this small event.
 */
const OPEN = 'syna:living-block-open'

export interface OpenRequest {
  /** The block the new one goes after, where the slash menu was opened. */
  anchorId?: string
}

export function openLivingBlockDialog(request: OpenRequest = {}): void {
  window.dispatchEvent(new CustomEvent<OpenRequest>(OPEN, { detail: request }))
}

export function onOpenLivingBlockDialog(listener: (request: OpenRequest) => void): () => void {
  const handle = (event: Event) => listener((event as CustomEvent<OpenRequest>).detail ?? {})
  window.addEventListener(OPEN, handle)
  return () => window.removeEventListener(OPEN, handle)
}
