import type { Schemas } from '@/api/client'

export type ReferenceState = Schemas['ReferenceState']

/** What a block that shows a whiteboard or a database can draw. */
export type EmbedState = 'loading' | 'available' | 'restricted' | 'removed' | 'error'

export interface EmbedInputs {
  /** What the page's references say of the target, once the server has listed it. */
  listed: ReferenceState | undefined
  /** The target as read by this person, if it was. */
  target: { trashed: boolean } | undefined
  /** Why reading the target failed: missing or forbidden look the same on purpose. */
  failure: 'hidden' | 'other' | null
}

/**
 * The state of an embed. The references of the page decide first; until the
 * server has listed a block just inserted, the target as read decides. A target
 * that can't be read shows as restricted, never as missing: that reveals nothing.
 */
export function embedState({ listed, target, failure }: EmbedInputs): EmbedState {
  if (listed === 'restricted') return 'restricted'
  if (listed === 'removed') return target && !target.trashed ? 'available' : 'removed'
  if (target) return target.trashed ? 'removed' : 'available'
  if (failure === 'hidden') return 'restricted'
  if (failure === 'other') return 'error'
  return 'loading'
}

/** Keeps a height within what a page can show comfortably. */
export function clampHeight(height: number, min: number, max: number): number {
  if (!Number.isFinite(height)) return min
  return Math.round(Math.min(max, Math.max(min, height)))
}
