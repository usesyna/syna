const PATIENCE_MS = 4000
const STEP_MS = 100

/**
 * Whether a half would ask before closing: every editor already says so to the browser when
 * the tab closes, and gets the same question here.
 */
export function hasUnsaved(half: Window): boolean {
  return !half.dispatchEvent(new Event('beforeunload', { cancelable: true }))
}

/** Gives what a half is saving the time to arrive. False when something is still on its way. */
export async function settled(half: Window): Promise<boolean> {
  // Drafts are kept when a page is left, which removing a frame does not always say.
  half.dispatchEvent(new Event('pagehide'))
  for (let waited = 0; hasUnsaved(half); waited += STEP_MS) {
    if (waited >= PATIENCE_MS) return false
    await new Promise((resolve) => setTimeout(resolve, STEP_MS))
  }
  return true
}
