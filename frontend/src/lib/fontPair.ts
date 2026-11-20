import type { Schemas } from '@/api/client'

/** The typeface pair of the instance, chosen by the instance admin. */
export type FontPair = Schemas['InstanceInfo']['font_pair']

export const FONT_PAIRS: readonly FontPair[] = ['syna', 'inter', 'editorial', 'system']
export const DEFAULT_FONT_PAIR: FontPair = 'syna'

// Read by the inline script of index.html, so the pair is there before the first paint.
const FONT_KEY = 'syna.font'

/**
 * Fetches the files of a pair on demand. Syna ships with the app and the system
 * stack has no files; Inter and Fraunces are separate styles, so a pair nobody
 * picked is never downloaded.
 */
export function loadFontPair(pair: FontPair): Promise<unknown> {
  if (pair === 'inter') return import('@/styles/fonts/inter.css')
  if (pair === 'editorial') return import('@/styles/fonts/fraunces.css')
  return Promise.resolve()
}

/** Puts the pair on the root (Syna is the bare tokens), loads it, and remembers it for the next load. */
export function applyFontPair(pair: FontPair): void {
  const root = document.documentElement
  if (pair === DEFAULT_FONT_PAIR) delete root.dataset.font
  else root.dataset.font = pair
  void loadFontPair(pair).catch(() => undefined)
  try {
    if (pair === DEFAULT_FONT_PAIR) localStorage.removeItem(FONT_KEY)
    else localStorage.setItem(FONT_KEY, pair)
  } catch {
    // storage unavailable
  }
}

/** The pair the inline script of index.html put on the root, or Syna. */
export function currentFontPair(): FontPair {
  const value = document.documentElement.dataset.font
  return FONT_PAIRS.find((pair) => pair === value) ?? DEFAULT_FONT_PAIR
}
