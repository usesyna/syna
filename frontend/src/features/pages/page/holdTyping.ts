// The longest the keys are held for a text that is still loading; then they go where they go.
const HOLD_MS = 10_000

/**
 * Leaving the title with Enter before the text can take the cursor: what is typed
 * meanwhile is kept for the text instead of landing in the title. The returned
 * function stops holding and gives back what was typed.
 */
export function holdTyping(): () => string {
  let typed = ''
  let holding = true
  const keep = (event: KeyboardEvent) => {
    if (event.metaKey || event.ctrlKey || event.altKey || event.isComposing) return
    if (event.key.length === 1) typed += event.key
    else if (event.key === 'Backspace') typed = typed.slice(0, -1)
    else return
    event.preventDefault()
  }
  const release = () => {
    if (holding) {
      holding = false
      clearTimeout(timer)
      window.removeEventListener('keydown', keep, true)
      window.removeEventListener('pointerdown', release, true)
    }
    return typed
  }
  const timer = setTimeout(release, HOLD_MS)
  if (document.activeElement instanceof HTMLElement) document.activeElement.blur()
  window.addEventListener('keydown', keep, true)
  // A click elsewhere means the person moved on.
  window.addEventListener('pointerdown', release, true)
  return release
}
