/** The files chosen for an action, by id. Every change makes a new set. */
export type Selection = ReadonlySet<string>

export const emptySelection: Selection = new Set()

/** Chooses a file, or lets it go when it was chosen. */
export function toggle(selection: Selection, id: string): Selection {
  const next = new Set(selection)
  if (next.has(id)) next.delete(id)
  else next.add(id)
  return next
}

/** A group (an upload batch, the whole list): all chosen lets them all go, else chooses them all. */
export function toggleAll(selection: Selection, ids: readonly string[]): Selection {
  const next = new Set(selection)
  if (groupState(selection, ids) === 'all') for (const id of ids) next.delete(id)
  else for (const id of ids) next.add(id)
  return next
}

/** Adds every id between two of them, both included, in the order they are listed. */
export function extend(
  selection: Selection,
  order: readonly string[],
  from: string | null,
  to: string,
): Selection {
  const start = from === null ? -1 : order.indexOf(from)
  const end = order.indexOf(to)
  if (end < 0) return selection
  const next = new Set(selection)
  if (start < 0) {
    next.add(to)
    return next
  }
  const [low, high] = start < end ? [start, end] : [end, start]
  for (const id of order.slice(low, high + 1)) next.add(id)
  return next
}

/** Whether a group is chosen whole, in part or not at all: its box is checked, mixed or empty. */
export function groupState(selection: Selection, ids: readonly string[]): 'all' | 'some' | 'none' {
  let chosen = 0
  for (const id of ids) if (selection.has(id)) chosen += 1
  if (!chosen) return 'none'
  return chosen === ids.length ? 'all' : 'some'
}

/** What stays chosen once some files are gone (trashed, restored, filtered away). */
export function without(selection: Selection, ids: readonly string[]): Selection {
  if (!ids.some((id) => selection.has(id))) return selection
  const next = new Set(selection)
  for (const id of ids) next.delete(id)
  return next
}
