/*
 * When the pointer near the left edge of the window means "show me the sidebar".
 *
 * Inside the zone the sidebar opens once the pointer has stayed there (or kept
 * coming left) for a short while. At the very edge it opens at once, unless the
 * pointer arrived fast: then it is probably on its way out of the window (to the
 * browser's back button, another screen), and leaving the window cancels it.
 * A pressed button means a drag or a selection: never then. Never for a touch.
 */

/** The zone, from the left edge of the window: three times the shell's gap. */
export const EDGE_ZONE_PX = 24
/** The very edge, where a pointer that slowed down opens the sidebar at once. */
export const EDGE_TOUCH_PX = 2
/** How long the pointer stays in the zone before the sidebar opens. */
export const EDGE_INTENT_MS = 100
/** Faster than this towards the edge (pixels per millisecond), it is passing by. */
export const EDGE_PASSING_SPEED = 1

export interface EdgeSample {
  x: number
  /** Milliseconds, from the event's time stamp. */
  t: number
  buttons: number
  pointerType: string
}

export type EdgeDecision = 'open' | 'wait' | 'idle'

export interface EdgeIntent {
  /** A pointer move: open now, wait for the intent delay, or nothing to do. */
  move: (sample: EdgeSample) => EdgeDecision
  /** The delay ran out with no move since: open if the pointer is still in the zone. */
  due: (t: number) => boolean
  /** The pointer left the window, or the sidebar opened: start over. */
  reset: () => void
}

export function createEdgeIntent(): EdgeIntent {
  let since: number | null = null
  let previous: EdgeSample | null = null

  return {
    move(sample) {
      const before = previous
      previous = sample
      if (sample.pointerType === 'touch' || sample.buttons !== 0 || sample.x > EDGE_ZONE_PX) {
        since = null
        return 'idle'
      }
      const elapsed = before ? sample.t - before.t : 0
      const speed = before && elapsed > 0 ? (before.x - sample.x) / elapsed : 0
      if (sample.x <= EDGE_TOUCH_PX && speed < EDGE_PASSING_SPEED) return 'open'
      since ??= sample.t
      return sample.t - since >= EDGE_INTENT_MS ? 'open' : 'wait'
    },
    due(t) {
      return since !== null && t - since >= EDGE_INTENT_MS
    },
    reset() {
      since = null
      previous = null
    },
  }
}
