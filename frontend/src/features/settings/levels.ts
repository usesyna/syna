import type { Level } from '@/api/hooks'

/** Where a new level can go, and the rank it gets there. */
export type Placement =
  | { kind: 'top'; rank: number; below: Level }
  | { kind: 'between'; rank: number; below: Level; above: Level }
  | { kind: 'bottom'; rank: number; above: Level }

/** Steps between the default ranks; a level added on top keeps the same spacing. */
const STEP = 10

/**
 * Every place a level can be added without moving the existing ones, most
 * restricted first: above the highest, between two levels whose ranks leave
 * room, or below the lowest when it is above zero. `levels` is sorted by rank.
 */
export function placements(levels: Level[]): Placement[] {
  if (levels.length === 0) return []
  const result: Placement[] = []
  const highest = levels[levels.length - 1]!
  result.push({ kind: 'top', rank: highest.rank + STEP, below: highest })
  for (let index = levels.length - 1; index > 0; index -= 1) {
    const above = levels[index]!
    const below = levels[index - 1]!
    if (above.rank - below.rank >= 2) {
      result.push({
        kind: 'between',
        rank: Math.floor((above.rank + below.rank) / 2),
        below,
        above,
      })
    }
  }
  const lowest = levels[0]!
  if (lowest.rank > 0)
    result.push({ kind: 'bottom', rank: Math.floor(lowest.rank / 2), above: lowest })
  return result
}

/** How many members see content of this rank: owners see everything. */
export function readersOf(rank: number, members: { clearance_rank: number; status: string }[]) {
  return members.filter((member) => member.status === 'active' && member.clearance_rank >= rank)
    .length
}
