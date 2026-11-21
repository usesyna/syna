/** The steps the table takes back and re-applies: cell edits and pastes. */

import type { Property, Row } from '../model/types'
import type { Schemas } from '@/api/client'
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
  revisions?: Map<string, RowTransition>
  /** When the step happened, to tell which of two actions is the latest. */
  at: number
  toast?: number
}

type RowRevision = Schemas['DatabaseRowRevision']
export type RowTransition = { before: RowRevision; after: RowRevision }

function sameRevision(a: RowRevision, b: RowRevision): boolean {
  return (
    a.version === b.version &&
    a.updated_at === b.updated_at &&
    a.level_rank === b.level_rank &&
    a.position === b.position
  )
}

/** Carry a confirmed replay across adjacent local steps for the same row. */
export function replayRevisions(
  remaining: HistoryStep[],
  step: HistoryStep,
  entries: HistoryEntry[],
  written: ReadonlyMap<string, RowTransition>,
  direction: 'undo' | 'redo',
): Map<string, RowTransition> {
  const undo = direction === 'undo'
  const current = undo ? 'after' : 'before'
  const restored = undo ? 'before' : 'after'
  const pending = new Map<string, number>()
  for (const { row } of step.entries) pending.set(row.id, (pending.get(row.id) ?? 0) + 1)
  for (const { row } of entries) pending.set(row.id, pending.get(row.id)! - 1)
  const replayed = new Map<string, RowTransition>()
  for (const [id, transition] of written) {
    const saved = step.revisions?.get(id)
    if (!saved || pending.get(id) !== 0 || !sameRevision(saved[current], transition.before))
      continue
    replayed.set(id, undo ? { before: transition.after, after: saved.after } : transition)
    for (let i = remaining.length - 1; i >= 0; i -= 1) {
      const previous = remaining[i]!
      const earlier = previous.revisions?.get(id)
      if (earlier && sameRevision(earlier[current], saved[restored])) {
        earlier[current] = transition.after
      }
      const created = previous.created?.findIndex((row) => row.id === id) ?? -1
      if (previous.created && created >= 0) {
        const row = previous.created[created]!
        if (sameRevision(row, saved[restored])) {
          previous.created[created] = { ...row, ...transition.after }
        }
      }
      if (created >= 0 || previous.entries.some(({ row }) => row.id === id)) break
    }
  }
  return replayed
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
      apply.push({
        row,
        prop,
        display: direction === 'undo' ? before : after,
        minimumLevel: entry.row.level_rank,
      })
    }
  }
  return apply
}
