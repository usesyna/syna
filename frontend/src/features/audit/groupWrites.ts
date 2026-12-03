export interface Writer {
  name?: string | null
  /** What the agent is called where it is shown, when not its name: its token's name. */
  label?: string | null
  tokenId?: string | null
  userId?: string | null
  assistant?: boolean
  /** Not a write of its own: what a token's write did along the way (with its token), or
   * what Syna did meanwhile (with no token and no person). */
  joins?: boolean
  /** The kind of thing written, or that Syna's own event follows: such an event joins a
   * burst only when the burst wrote that kind of thing. */
  target?: string | null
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

/**
 * Consecutive writes of one agent, in the order given. An event marked ``joins`` (what a
 * write did along the way) never starts a burst: it stays inside one when it is the same
 * token's, and Syna's own events only between two of its writes and about what they wrote.
 */
export function groupWrites<T>(items: readonly T[], writerOf: (item: T) => Writer | null) {
  const groups: { writer: Writer | null; items: [T, ...T[]]; writes: T[] }[] = []
  // Syna's own events after a burst, until a write shows whether the burst goes on.
  let pending: T[] = []
  const flush = () => {
    for (const item of pending) groups.push({ writer: null, items: [item], writes: [] })
    pending = []
  }
  // Whether Syna's events held back are about what the burst wrote, or what its next
  // write writes: in either order of the log, the writes on both sides count.
  const related = (writes: readonly T[], next?: Writer) =>
    pending.every((held) => {
      const target = writerOf(held)?.target
      return target === next?.target || writes.some((write) => writerOf(write)?.target === target)
    })
  for (const item of items) {
    const writer = writerOf(item)
    const previous = groups.at(-1)
    const burst = previous?.writer
    if (writer?.joins) {
      const sameToken =
        Boolean(writer.tokenId) &&
        writer.tokenId === burst?.tokenId &&
        writer.userId === burst?.userId
      if (previous && sameToken && related(previous.writes)) {
        previous.items.push(...pending, item)
        pending = []
      } else if (!writer.tokenId && !writer.userId && previous && burst && writer.target) {
        pending.push(item)
      } else {
        flush()
        groups.push({ writer: null, items: [item], writes: [] })
      }
      continue
    }
    if (
      writer &&
      previous &&
      burst &&
      sameWriter(burst, writer) &&
      related(previous.writes, writer)
    ) {
      previous.items.push(...pending, item)
      previous.writes.push(item)
      pending = []
    } else {
      flush()
      groups.push({ writer, items: [item], writes: writer ? [item] : [] })
    }
  }
  flush()
  return groups
}
