// Blocks this person just added from the "/" menu: only theirs takes the focus, once.
const fresh = new Set<string>()

export function markFresh(blockId: string) {
  fresh.add(blockId)
}

export function takeFresh(blockId: string): boolean {
  return fresh.delete(blockId)
}
