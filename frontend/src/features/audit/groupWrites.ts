export interface Writer {
  name?: string | null
  tokenId?: string | null
  userId?: string | null
  assistant?: boolean
}

function sameWriter(previous: Writer, current: Writer) {
  if (previous.userId !== current.userId || previous.assistant !== current.assistant) return false
  // One token can serve several clients: each is its own agent.
  if (previous.tokenId || current.tokenId) {
    return (
      previous.tokenId === current.tokenId && (previous.name ?? null) === (current.name ?? null)
    )
  }
  return current.assistant || Boolean(current.name && previous.name === current.name)
}

export function groupWrites<T>(items: readonly T[], writerOf: (item: T) => Writer | null) {
  const groups: { writer: Writer | null; items: [T, ...T[]] }[] = []
  for (const item of items) {
    const writer = writerOf(item)
    const previous = groups.at(-1)
    if (previous?.writer && writer && sameWriter(previous.writer, writer)) {
      previous.items.push(item)
    } else {
      groups.push({ writer, items: [item] })
    }
  }
  return groups
}
