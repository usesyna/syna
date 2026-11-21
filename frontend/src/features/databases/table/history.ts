/** The steps the table takes back and re-applies: cell edits and pastes. */

import type { Property, Row } from '../model/types'
import type { CellChange } from '../model/spreadsheet'
import { cellValue, sameCellValue } from '../model/values'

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

export function remember(stack: HistoryStep[], step: HistoryStep): void {
  stack.push(step)
  if (stack.length > HISTORY_LIMIT) stack.shift()
}

/**
 * Restore only cells that still hold the expected value in the freshly read row.
 */
export function planHistory(
  step: HistoryStep,
  currentRows: ReadonlyMap<string, Row | null>,
  direction: 'undo' | 'redo',
): CellChange[] {
  const apply: CellChange[] = []
  for (const entry of step.entries) {
    const row = currentRows.get(entry.row.id)
    const { prop, before, after } = entry
    const expected = direction === 'undo' ? after : before
    if (row && !row.trashed_at && sameCellValue(prop, cellValue(row, prop), expected)) {
      apply.push({ row, prop, display: direction === 'undo' ? before : after })
    }
  }
  return apply
}
