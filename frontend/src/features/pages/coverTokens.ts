import type { CoverToken } from './api'

/** The built-in covers, in the order they are offered; the server knows the same names. */
export const COVER_TOKENS: readonly CoverToken[] = [
  'pine',
  'rose',
  'ochre',
  'indigo',
  'clay',
  'slate',
]

// Each cover is one of the identity colours of the design tokens.
const IDENTITY: Record<CoverToken, number> = {
  pine: 1,
  rose: 2,
  ochre: 3,
  indigo: 4,
  clay: 5,
  slate: 6,
}

/** A built-in cover as a background: its colour fading toward the paper of the page. */
export function coverBackground(token: CoverToken): string {
  const colour = `var(--identity-${IDENTITY[token]})`
  return `linear-gradient(135deg, ${colour}, color-mix(in oklab, ${colour} 38%, var(--color-surface)))`
}
