/**
 * The last database action that showed an "Undo" toast. Cmd/Ctrl+Z in the table takes it back
 * through the same function as the toast button, for as long as that button is still there.
 */

interface Offer {
  databaseId: string
  restore: () => void
  dismiss: () => void
  at: number
  timer: ReturnType<typeof setTimeout>
}

/** A little less than the toast stays, so that the button is still there when this runs out. */
export const OFFER_MS = 4500

let offer: Offer | null = null

function drop() {
  if (offer) clearTimeout(offer.timer)
  offer = null
}

/** Remembers the restore of the toast just shown; it replaces any earlier one. */
export function offerUndo(databaseId: string, restore: () => void, dismiss: () => void): void {
  drop()
  const timer = setTimeout(() => {
    offer = null
  }, OFFER_MS)
  offer = { databaseId, restore, dismiss, at: Date.now(), timer }
}

/** The toast's own button was used: nothing is left to take back. */
export function settleOffer(restore: () => void): void {
  if (offer?.restore === restore) drop()
}

/** When the offer for this database was made, if it is still possible. */
export function offerTime(databaseId: string): number | null {
  return offer && offer.databaseId === databaseId ? offer.at : null
}

/** Takes the action back and dismisses its toast. */
export function takeOffer(databaseId: string): boolean {
  if (!offer || offer.databaseId !== databaseId) return false
  const { restore, dismiss } = offer
  drop()
  dismiss()
  restore()
  return true
}

export function clearOffer(): void {
  drop()
}
