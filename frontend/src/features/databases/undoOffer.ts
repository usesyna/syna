/** Tracks Undo actions while their toasts are open. */
import { historyOrder } from '@/lib/historyShortcut'
import type { HistoryDirection } from '@/lib/historyShortcut'

export type ReplayAction = () => Promise<ReplayAction | boolean | void>

interface Offer {
  restore: () => void
  dismiss: () => void
  at: number
}

const offers = new Map<string, Offer[]>()
const keyOf = (scope: string, direction: HistoryDirection) => JSON.stringify([scope, direction])

export function offerUndo(
  scope: string,
  restore: () => void,
  dismiss: () => void,
  direction: HistoryDirection = 'undo',
): void {
  const key = keyOf(scope, direction)
  const active = offers.get(key) ?? []
  active.push({ restore, dismiss, at: historyOrder() })
  if (active.length > 50) active.shift()
  offers.set(key, active)
}

export function settleOffer(restore: () => void): void {
  for (const [scope, active] of offers) {
    const remaining = active.filter((item) => item.restore !== restore)
    if (remaining.length) offers.set(scope, remaining)
    else offers.delete(scope)
  }
}

export function offerTime(scope: string, direction: HistoryDirection = 'undo'): number | null {
  return offers.get(keyOf(scope, direction))?.at(-1)?.at ?? null
}

export function takeOffer(scope: string, direction: HistoryDirection = 'undo'): boolean {
  const offer = offers.get(keyOf(scope, direction))?.at(-1)
  if (!offer) return false
  settleOffer(offer.restore)
  offer.dismiss()
  offer.restore()
  return true
}

export function clearOffer(): void {
  offers.clear()
}

export function clearRedoOffers(scope: string) {
  offers.delete(keyOf(scope, 'redo'))
}
