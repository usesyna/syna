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

/**
 * The block's own view, as far as it was read: `fallback` only once the server said there
 * is none for this reader (the block then shows the database's first view), also over a
 * view read before, `error` when reading it failed otherwise, so that no other view stands
 * in for it.
 */
export function ownViewState({
  pending,
  found,
  failure,
}: {
  pending: boolean
  found: boolean
  failure: 'hidden' | 'other' | null
}): 'loading' | 'ready' | 'fallback' | 'error' {
  // Withdrawn since it was read: what was read before is not shown any more.
  if (failure === 'hidden') return 'fallback'
  if (found) return 'ready'
  if (failure === 'other') return 'error'
  return pending ? 'loading' : 'fallback'
}

/** The name of a new view for a page: the database's title, within a view name's 120 characters. */
export function ownViewName(title: string, fallback: string): string {
  return Array.from(title.trim() || fallback)
    .slice(0, 120)
    .join('')
    .trim()
}

/** Keeps a height within what a page can show comfortably. */
export function clampHeight(height: number, min: number, max: number): number {
  if (!Number.isFinite(height)) return min
  return Math.round(Math.min(max, Math.max(min, height)))
}
