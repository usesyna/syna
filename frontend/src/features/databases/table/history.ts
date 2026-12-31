/** The changes a database can take back or reapply. */

import type { Property, Row, RowDetail } from '../model/types'
import type { QueryClient } from '@tanstack/react-query'
import type { Schemas } from '@/api/client'
import { historyOwnerKey } from '@/lib/historyOwner'
import { warnUntilSaved } from '@/lib/leaving'
import type { CellChange, CellSource } from '../model/spreadsheet'
import { cellValue, sameCellValue, writeValueOf } from '../model/values'
import { clearRedoOffers } from '../undoOffer'

export interface HistoryEntry {
  row: Row
  prop: Property
  /** What the cell held before the step. */
  before: unknown
  /** What the step wrote. */
  after: unknown
}

export type AppendedRow = Row & { history_revision?: string; restoreToken?: string }

export interface HistoryStep {
  entries: HistoryEntry[]
  created?: AppendedRow[]
  placement?: Schemas['SpreadsheetRowPlacement']
  revisions?: Map<string, RowTransition>
  undoTokens?: Record<string, string> | null
  /** When the step happened, to tell which of two actions is the latest. */
  at: number
  toast?: number
}

type RowRevision = Schemas['DatabaseRowRevision'] & { history_revision: string }
export type SpreadsheetResult = Schemas['SpreadsheetResult'] &
  Partial<Schemas['SpreadsheetHistoryResult']> & {
    /** The rules of a status do not allow it: the person was told why. */
    refused?: boolean
  }
export type HistoryChange = CellChange & { expectedValue?: unknown; expectedRevision?: string }
export type RowTransition = { before: RowRevision; after: RowRevision }

function rowRevision({
  version,
  updated_at,
  level_rank,
  position,
  history_revision,
}: RowRevision): RowRevision {
  return { version, updated_at, level_rank, position, history_revision }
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
    if (
      !saved ||
      pending.get(id) !== 0 ||
      (!step.undoTokens?.[id] &&
        saved[current].history_revision !== transition.before.history_revision)
    )
      continue
    replayed.set(id, undo ? { before: transition.after, after: saved.after } : transition)
    for (let i = remaining.length - 1; i >= 0; i -= 1) {
      const previous = remaining[i]!
      const earlier = previous.revisions?.get(id)
      if (earlier && earlier[current].history_revision === saved[restored].history_revision) {
        earlier[current] = transition.after
      }
      const created = previous.created?.findIndex((row) => row.id === id) ?? -1
      if (previous.created && created >= 0) {
        const row = previous.created[created]!
        if (row.history_revision === saved[restored].history_revision) {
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
  currentRows: ReadonlyMap<string, (Row & Pick<RowDetail, 'history_revision'>) | null>,
  direction: 'undo' | 'redo',
): HistoryChange[] {
  const apply: HistoryChange[] = []
  for (const entry of step.entries) {
    const row = currentRows.get(entry.row.id)
    const { prop, before, after } = entry
    const expected = direction === 'undo' ? after : before
    const revision = step.revisions?.get(entry.row.id)?.[direction === 'undo' ? 'after' : 'before']
    if (
      row &&
      revision &&
      !row.trashed_at &&
      (row.history_revision === revision.history_revision || step.undoTokens?.[row.id]) &&
      sameCellValue(prop, cellValue(row, prop), expected)
    ) {
      apply.push({
        row,
        prop,
        display: direction === 'undo' ? before : after,
        minimumLevel: entry.row.level_rank,
        expectedRevision: revision.history_revision,
      })
    }
  }
  return apply
}

interface DatabaseHistory {
  scope: string
  undo: HistoryStep[]
  redo: HistoryStep[]
  readonly busy: boolean
  setBusy: (busy: boolean) => void
  replaying?: Promise<void>
  rowWrites: Map<string, Promise<void>>
  confirmedRows: Map<string, { from: number; row: Row }>
  pending: Promise<void>
  pendingAt: number | null
}

const histories = new WeakMap<QueryClient, Map<string, DatabaseHistory>>()

export function databaseHistory(
  client: QueryClient,
  databaseId: string,
  workspaceId?: string,
): DatabaseHistory {
  const scope = `database:${historyOwnerKey(client, workspaceId)}:${databaseId}`
  let databases = histories.get(client)
  if (!databases) {
    databases = new Map()
    histories.set(client, databases)
  }
  let history = databases.get(scope)
  if (!history) {
    let busy = false
    history = {
      scope,
      undo: [],
      redo: [],
      get busy() {
        return busy
      },
      setBusy(value) {
        busy = value
      },
      rowWrites: new Map(),
      confirmedRows: new Map(),
      pending: Promise.resolve(),
      pendingAt: null,
    }
    databases.set(scope, history)
  }
  return history
}

export function recordHistory(history: DatabaseHistory, step: HistoryStep): void {
  remember(history.undo, step)
  history.redo.length = 0
  clearRedoOffers(history.scope)
}

export function latestLocalRow(history: DatabaseHistory, row: Row): Row {
  const saved = history.confirmedRows.get(row.id)
  return saved && row.version >= saved.from && row.version < saved.row.version ? saved.row : row
}

/** Queue writes on overlapping rows and retain the contiguous revisions confirmed in this tab. */
export function queueRowWrites(
  history: DatabaseHistory,
  ids: string[],
  write: () => ReturnType<typeof writeHistoryCells>,
) {
  const saving = Promise.all([history.replaying, ...ids.map((id) => history.rowWrites.get(id))])
    .then(write)
    .then((result) => {
      for (const [id, row] of result.rows) {
        const before = result.revisions.get(id)!.before.version
        const previous = history.confirmedRows.get(id)
        history.confirmedRows.delete(id)
        history.confirmedRows.set(id, {
          from: previous?.row.version === before ? previous.from : before,
          row,
        })
        if (history.confirmedRows.size > HISTORY_LIMIT)
          history.confirmedRows.delete(history.confirmedRows.keys().next().value!)
      }
      return result
    })
  const done = saving.then(() => {
    for (const id of ids) if (history.rowWrites.get(id) === done) history.rowWrites.delete(id)
  })
  for (const id of ids) history.rowWrites.set(id, done)
  warnUntilSaved(saving)
  return saving
}

export function queueHistory(
  history: DatabaseHistory,
  at: number,
  saving: Promise<{
    entries: HistoryEntry[]
    revisions: Map<string, RowTransition>
    placement?: Schemas['SpreadsheetRowPlacement']
    undoTokens?: Record<string, string> | null
  }>,
) {
  history.pendingAt = at
  const settled = history.pending.then(async () => {
    const { entries, revisions, placement, undoTokens } = await saving
    if (entries.length) recordHistory(history, { entries, revisions, placement, undoTokens, at })
  })
  history.pending = settled
  void settled.finally(() => {
    if (history.pendingAt === at) history.pendingAt = null
  })
}

export async function writeHistoryCells(
  writeCells: (body: Schemas['SpreadsheetWrite']) => Promise<SpreadsheetResult | null>,
  changes: HistoryChange[],
  {
    sources = [],
    appended = [],
    defaults = {},
    placement,
    undoTokens,
  }: {
    sources?: CellSource[]
    appended?: Schemas['SpreadsheetCell'][]
    defaults?: Record<string, unknown>
    placement?: Schemas['SpreadsheetRowPlacement']
    undoTokens?: Record<string, string> | null
  } = {},
) {
  const cells = changes.map(
    ({
      row,
      prop,
      display,
      sources,
      minimumLevel,
      expectedRevision,
      expectedValue = cellValue(row, prop),
    }) => ({
      row_id: row.id,
      property_id: prop.id,
      expected_version: row.version,
      expected_history_revision: expectedRevision,
      expected_property_type: prop.type,
      expected_value: expectedValue ?? null,
      minimum_level: minimumLevel ?? row.level_rank,
      value: writeValueOf(prop, display) ?? null,
      sources,
    }),
  )
  const requested = [...cells, ...appended]
  const result = requested.length
    ? await writeCells({ cells: requested, sources, defaults, placement, undo_tokens: undoTokens })
    : null
  const entries: HistoryEntry[] = []
  const revisions = new Map<string, RowTransition>()
  const properties = new Map(changes.map(({ prop }) => [prop.id, prop]))
  let previousPlacement: Schemas['SpreadsheetRowPlacement'] | undefined
  for (const {
    row,
    previous,
    previous_history_revision,
    previous_values,
    previous_placement,
  } of result?.updated ?? []) {
    if (previous_placement) {
      previousPlacement = {
        row_id: row.id,
        ...previous_placement,
        position_hint: previous.position,
      }
    }
    for (const [id, before] of Object.entries(previous_values)) {
      const prop = properties.get(id)!
      entries.push({ row, prop, before, after: cellValue(row, prop) })
    }
    revisions.set(row.id, {
      before: { ...previous, history_revision: previous_history_revision },
      after: rowRevision(row),
    })
  }
  return {
    failed: requested.length > 0 && !result,
    refused: Boolean(result?.refused),
    entries,
    revisions,
    skipped: result?.skipped ?? requested.map((_, index) => index),
    created: result?.created ?? [],
    rows: new Map(result?.updated.map(({ row }) => [row.id, row])),
    placement: previousPlacement,
    undoTokens: result?.undo_tokens,
  }
}
