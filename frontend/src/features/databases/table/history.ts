/** The steps the table takes back and re-applies: cell edits and pastes. */

import type { Property, Row } from '../model/types'
import { cellValue } from '../model/values'

export interface HistoryEntry {
  row: Row
  prop: Property
  /** What the cell held before the step. */
  before: unknown
  /** What the step wrote. */
  after: unknown
}

export interface HistoryStep {
  entries: HistoryEntry[]
  created?: Row[]
  /** When the step happened, to tell which of two actions is the latest. */
  at: number
  toast?: number
}

export const HISTORY_LIMIT = 50

export function sameValue(a: unknown, b: unknown): boolean {
  return JSON.stringify(a ?? null) === JSON.stringify(b ?? null)
}

export function remember(stack: HistoryStep[], step: HistoryStep): void {
  stack.push(step)
  if (stack.length > HISTORY_LIMIT) stack.shift()
}

/**
 * What a redo writes: the cells that still hold what the undo left, with the value the step wrote.
 * A cell that changed since (by someone else, or by a later edit) is left alone and counted.
 */
export function planRedo(
  step: HistoryStep,
  currentRow: (row: Row) => Row,
): { apply: { row: Row; prop: Property; display: unknown }[]; skipped: number } {
  const apply: { row: Row; prop: Property; display: unknown }[] = []
  let skipped = 0
  for (const entry of step.entries) {
    const row = currentRow(entry.row)
    // After the undo the cell holds what the step found there.
    if (sameValue(cellValue(row, entry.prop), entry.before)) {
      apply.push({ row, prop: entry.prop, display: entry.after })
    } else {
      skipped += 1
    }
  }
  return { apply, skipped }
}
