import type { Schemas } from '@/api/client'

export type BoardCard = Schemas['WhiteboardCard']

/** What a card can draw. */
export type CardState = 'loading' | 'available' | 'restricted' | 'removed'

/**
 * The state of a card. The server's answer decides; a card it has not listed
 * yet (just drawn, or beyond what one answer resolves) waits while an answer is
 * on its way, and otherwise shows as restricted: it never claims more than the
 * reader may know.
 */
export function cardState(entry: BoardCard | undefined, waiting: boolean): CardState {
  if (entry) return entry.state
  return waiting ? 'loading' : 'restricted'
}

/** Below this zoom a card shows its title alone, drawn large enough to read. */
export const TITLE_ONLY_ZOOM = 0.5

/** The size of the title, in scene pixels, so that it reads about this size on screen. */
export function titleSize(zoom: number, cardHeight: number): number {
  const onScreen = zoom < TITLE_ONLY_ZOOM ? 14 : 15
  const size = onScreen / Math.max(zoom, 0.05)
  return Math.round(Math.max(12, Math.min(size, cardHeight * 0.3)))
}

/** The default size of a new card, in scene pixels. */
export const CARD_SIZE = { width: 300, height: 156 }
