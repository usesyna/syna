import type { Schemas } from '@/api/client'
import { applyFavicon } from './favicon'

/** The colour palette of the instance, chosen by the instance admin. */
export type Palette = Schemas['InstanceInfo']['palette']

export const PALETTES: readonly Palette[] = ['pine', 'indigo', 'slate', 'plum', 'ochre', 'brick']
export const DEFAULT_PALETTE: Palette = 'pine'

// Read by the inline script of index.html, so the palette is there before the first paint.
const PALETTE_KEY = 'syna.palette'
const THEME_COLOR_KEY = 'syna.themeColor'

/**
 * Puts the palette on the root (pine is the bare tokens), remembers it for the
 * next load, and tints the browser chrome and the favicon with it.
 */
export function applyPalette(palette: Palette): void {
  const root = document.documentElement
  if (palette === DEFAULT_PALETTE) delete root.dataset.palette
  else root.dataset.palette = palette
  const themeColor = getComputedStyle(root).getPropertyValue('--color-mark-tile').trim()
  const meta = document.querySelector<HTMLMetaElement>('meta[name="theme-color"]')
  if (meta && themeColor) meta.content = themeColor
  applyFavicon(palette, palette === DEFAULT_PALETTE)
  try {
    if (palette === DEFAULT_PALETTE) {
      localStorage.removeItem(PALETTE_KEY)
      localStorage.removeItem(THEME_COLOR_KEY)
    } else {
      localStorage.setItem(PALETTE_KEY, palette)
      if (themeColor) localStorage.setItem(THEME_COLOR_KEY, themeColor)
    }
  } catch {
    // storage unavailable
  }
}
