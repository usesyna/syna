import type { Schemas } from '@/api/client'

/** The size of the interface text, in percent of the default; saved with the account. */
export type TextSize = Schemas['UserOut']['text_size']

export const TEXT_SIZES: readonly TextSize[] = [90, 100, 110, 125]
export const DEFAULT_TEXT_SIZE: TextSize = 100

// Read by the inline script of index.html, so the size is there before the first paint.
const TEXT_SIZE_KEY = 'syna.textSize'

/**
 * Sets the root font size, which every rem text size follows (spacing stays in
 * pixels), and remembers it for the next load. 100 is the bare default.
 */
export function applyTextSize(size: TextSize): void {
  const root = document.documentElement
  root.style.fontSize = size === DEFAULT_TEXT_SIZE ? '' : `${size}%`
  try {
    if (size === DEFAULT_TEXT_SIZE) localStorage.removeItem(TEXT_SIZE_KEY)
    else localStorage.setItem(TEXT_SIZE_KEY, String(size))
  } catch {
    // storage unavailable
  }
}
