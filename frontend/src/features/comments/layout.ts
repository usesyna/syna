import { commentBlockSelector } from './anchor'

/** A card beside the text: where its passage starts, and how tall it is. */
export interface RailItem {
  id: string
  top: number
  height: number
}

/**
 * Where each card of the margin goes: as close to its passage as it can
 * without overlapping the others. The active card sits exactly beside its
 * passage; the cards above it move up and the ones below move down.
 */
export function stackCards(items: RailItem[], activeId: string | null, gap: number) {
  const sorted = [...items].sort((a, b) => a.top - b.top)
  const placed = new Map<string, number>()
  if (sorted.length === 0) return placed
  const pivot = Math.max(
    0,
    sorted.findIndex((item) => item.id === activeId),
  )
  const y: number[] = sorted.map((item) => item.top)
  for (let index = pivot + 1; index < sorted.length; index += 1) {
    const previous = sorted[index - 1]!
    y[index] = Math.max(y[index]!, y[index - 1]! + previous.height + gap)
  }
  for (let index = pivot - 1; index >= 0; index -= 1) {
    y[index] = Math.min(y[index]!, y[index + 1]! - sorted[index]!.height - gap)
  }
  sorted.forEach((item, index) => placed.set(item.id, y[index]!))
  return placed
}

const SAFE_ID = /^[0-9a-fA-F-]{1,64}$/

/**
 * The stylesheet that highlights the passages of open threads, the active one
 * more strongly. Ids that are not plain UUIDs are skipped.
 */
export function highlightRules(
  open: string[],
  active: string | null,
  blockAnchors: ReadonlyMap<string, string> = new Map(),
): string {
  const selector = (id: string) => `.syna-editor [data-comment-thread="${id}"]`
  const ids = open.filter((id) => SAFE_ID.test(id) && !blockAnchors.has(id))
  const rules: string[] = []
  if (ids.length) {
    rules.push(
      `${ids.map(selector).join(',')}{background-color:var(--comment-highlight);` +
        `box-shadow:inset 0 -1.5px 0 var(--comment-underline);cursor:pointer}`,
    )
  }
  if (active && SAFE_ID.test(active) && !blockAnchors.has(active)) {
    rules.push(
      `${selector(active)}{background-color:var(--comment-highlight-active);` +
        `box-shadow:inset 0 -3px 0 var(--comment-underline-active)}`,
    )
  }
  for (const id of [
    ...open.filter((id) => id !== active),
    ...(active && open.includes(active) ? [active] : []),
  ]) {
    const blockId = blockAnchors.get(id)
    if (!blockId) continue
    const color = id === active ? '--comment-underline-active' : '--comment-underline'
    rules.push(
      `.syna-editor ${commentBlockSelector(blockId)}{border-radius:var(--radius-lg);outline:1px solid var(${color});outline-offset:2px}`,
    )
  }
  return rules.join('\n')
}
