import { useQueryClient } from '@tanstack/react-query'
import type { QueryClient } from '@tanstack/react-query'
import { useEffect, useRef, useSyncExternalStore } from 'react'
import { useRealtime } from '@/api/RealtimeProvider'
import { RESYNC } from '@/api/realtime'
import { guardHistoryAccount } from '@/lib/historyOwner'
import { rowAutomationHistoryKey } from './automation/api'
import {
  databaseKeys,
  fetchRow,
  hasPendingWrites,
  invalidateRows,
  knownRowVersion,
  mergeSpreadsheetRow,
} from './api'
import type { RowDetail } from './model/types'

/** What a burst of events asks for: these rows, or the whole open view. */
export interface Batch {
  rows: Set<string>
  all: boolean
}

interface RefresherOptions {
  /** Quiet time after the last event before reading again. */
  delay: number
  /** The longest an event may wait while more keep arriving. */
  maxWait: number
  /** Whether the person is typing: reading again would pull the text from under them. */
  busy: () => boolean
  refresh: (batch: Batch) => void
  /** While they are typing: shows these changed rows where they stand, moving nothing. */
  show?: (rows: Set<string>) => void
}

/**
 * Collects the events of a burst and reads once: after `delay` of quiet (or
 * `maxWait` at most), and not while `busy` says someone is typing, then it asks
 * again after another `delay`.
 */
export function createRefresher({ delay, maxWait, busy, refresh, show }: RefresherOptions) {
  let batch: Batch = { rows: new Set(), all: false }
  // Rows changed since they were last shown while the person types.
  let unseen = new Set<string>()
  let timer: ReturnType<typeof setTimeout> | null = null
  let first = 0
  let pending = false

  function flush() {
    timer = null
    if (!pending) return
    if (busy()) {
      if (unseen.size) show?.(unseen)
      unseen = new Set()
      timer = setTimeout(flush, delay)
      return
    }
    const ready = batch
    batch = { rows: new Set(), all: false }
    unseen = new Set()
    pending = false
    refresh(ready)
  }

  function schedule() {
    const now = Date.now()
    if (!pending) first = now
    pending = true
    if (timer) clearTimeout(timer)
    timer = setTimeout(flush, Math.max(0, Math.min(delay, first + maxWait - now)))
  }

  return {
    row(id: string) {
      batch.rows.add(id)
      unseen.add(id)
      schedule()
    },
    all() {
      batch.all = true
      schedule()
    },
    dispose() {
      if (timer) clearTimeout(timer)
      timer = null
      pending = false
    },
  }
}

const TEXT_FIELD =
  'input:not([type=checkbox]):not([type=radio]):not([type=file]), textarea, [contenteditable=true], [contenteditable=""]'

/** Whether a text field of the grid or of an open row has the cursor, or a change is on its way. */
export function isTypingInRows(): boolean {
  if (hasPendingWrites()) return true
  const active = document.activeElement
  if (!(active instanceof HTMLElement)) return false
  return (
    active.matches(TEXT_FIELD) &&
    Boolean(active.closest('[data-database-scroller], [data-row-peek], [data-row-properties]'))
  )
}

/** Reads again the rows of a database that are open one by one. */
function refreshOpenRows(queryClient: QueryClient, databaseId: string) {
  void queryClient.invalidateQueries({
    queryKey: ['databases', 'row'],
    predicate: ({ state }) => (state.data as RowDetail | undefined)?.database_id === databaseId,
  })
}

/** Reads again who the members and the people invited are, after some joined or were withdrawn. */
export function refreshPeople(queryClient: QueryClient) {
  void queryClient.invalidateQueries({
    predicate: ({ queryKey: [scope, , kind] }) =>
      scope === 'workspaces' && (kind === 'members' || kind === 'invites'),
  })
}

/** Keeps a row open on a page of its own in step when many rows change at once, once nobody
 * is typing in it. */
export function useLiveRow(databaseId: string) {
  const queryClient = useQueryClient()
  const refresher = useRef<ReturnType<typeof createRefresher> | null>(null)
  useEffect(() => {
    const instance = createRefresher({
      delay: 600,
      maxWait: 3000,
      busy: isTypingInRows,
      refresh: () => refreshOpenRows(queryClient, databaseId),
    })
    refresher.current = instance
    return () => {
      instance.dispose()
      refresher.current = null
    }
  }, [queryClient, databaseId])
  useRealtime<{ database_id: string }>('database_rows.changed', (event) => {
    if (event.database_id !== databaseId) return
    refresher.current?.all()
    refreshPeople(queryClient)
  })
}

/** What to read again for a burst: the open rows, and the lists of the view. */
export function refreshBatch(queryClient: QueryClient, databaseId: string, batch: Batch) {
  if (batch.all) refreshOpenRows(queryClient, databaseId)
  for (const id of batch.rows) {
    void queryClient.invalidateQueries({ queryKey: databaseKeys.row(id) })
    void queryClient.invalidateQueries({ queryKey: rowAutomationHistoryKey(id) })
  }
  void invalidateRows(queryClient, databaseId)
  void queryClient.invalidateQueries({ queryKey: databaseKeys.detail(databaseId) })
}

/** Rows read one by one while the person types; a larger burst waits for the whole view. */
const SHOWN_WHILE_TYPING = 10

/**
 * Shows what others changed in rows already on the screen while the person writes in a
 * cell: the values change in place, and no row comes, goes or moves until they stop.
 * The cell being written keeps its text, and saving it still says if someone changed it.
 */
export async function showInPlace(
  queryClient: QueryClient,
  databaseId: string,
  rows: Set<string>,
  signal: AbortSignal,
): Promise<void> {
  // Who asked is who may see the answer.
  const sameAccount = guardHistoryAccount(queryClient)
  // An open row has text fields of its own, and a write on its way brings the row back.
  const inGrid = () =>
    !hasPendingWrites() && Boolean(document.activeElement?.closest('[data-database-grid]'))
  if (rows.size > SHOWN_WHILE_TYPING || !inGrid()) return
  const known = [...rows].filter((id) => knownRowVersion(queryClient, databaseId, id) >= 0)
  await Promise.all(
    known.map(async (id) => {
      // A row out of reach now leaves with the next reading of the view.
      const row = await fetchRow(id, signal).catch(() => null)
      if (row && !signal.aborted && sameAccount() && inGrid())
        mergeSpreadsheetRow(queryClient, databaseId, row)
    }),
  )
}

interface RowEvent {
  database_id: string
  row_id: string
  version?: number
}

/**
 * Keeps the rows of an open database in step with what others do: a row created,
 * changed, trashed or restored, or many imported at once, is read again soon after. While
 * someone is typing in the table or in an open row, only values already on the screen
 * change (`showInPlace`).
 */
/** Open row listeners per database. */
const rowListeners = new Map<string, number>()

/**
 * Rows cached while nobody listened to the database may have missed changes: the first
 * listener to open reads them again once. Remounting a view alone never refetches.
 */
function catchUp(queryClient: QueryClient, databaseId: string) {
  const cached = queryClient
    .getQueryCache()
    .findAll({ queryKey: databaseKeys.rows(databaseId) })
    .some((query) => query.state.dataUpdatedAt > 0)
  if (cached) void queryClient.invalidateQueries({ queryKey: databaseKeys.rows(databaseId) })
}

export function useLiveRows(databaseId: string) {
  const queryClient = useQueryClient()
  const refresher = useRef<ReturnType<typeof createRefresher> | null>(null)
  useEffect(() => {
    const open = rowListeners.get(databaseId) ?? 0
    rowListeners.set(databaseId, open + 1)
    if (open === 0) catchUp(queryClient, databaseId)
    return () => {
      const left = (rowListeners.get(databaseId) ?? 1) - 1
      if (left > 0) rowListeners.set(databaseId, left)
      else rowListeners.delete(databaseId)
    }
  }, [queryClient, databaseId])
  useEffect(() => {
    const closed = new AbortController()
    const instance = createRefresher({
      delay: 600,
      maxWait: 3000,
      busy: isTypingInRows,
      refresh: (batch) => refreshBatch(queryClient, databaseId, batch),
      show: (rows) => void showInPlace(queryClient, databaseId, rows, closed.signal),
    })
    refresher.current = instance
    return () => {
      instance.dispose()
      closed.abort()
      refresher.current = null
    }
  }, [queryClient, databaseId])

  const touched = (event: RowEvent, skipKnown: boolean) => {
    if (event.database_id !== databaseId) return
    // Our own change comes back as an event too: what is already known needs no reading.
    if (skipKnown && event.version !== undefined) {
      if (knownRowVersion(queryClient, databaseId, event.row_id) >= event.version) return
    }
    refresher.current?.row(event.row_id)
  }
  useRealtime<RowEvent>('database_row.created', (event) => touched(event, true))
  useRealtime<RowEvent>('database_row.updated', (event) => touched(event, true))
  useRealtime<RowEvent>('database_row.automation_changed', (event) => touched(event, false))
  // The cover of a row's page shows on gallery cards; it has no version of its own.
  useRealtime<RowEvent>('database_row.cover_changed', (event) => touched(event, false))
  // A pull request that names the row came, changed or went away.
  useRealtime<RowEvent>('database_row.links_changed', (event) => touched(event, false))
  // A reorder changes the lists even when the row's values have the same version.
  useRealtime<RowEvent>('database_row.moved', (event) => touched(event, false))
  useRealtime<RowEvent>('database_row.trashed', (event) => touched(event, false))
  useRealtime<RowEvent>('database_row.restored', (event) => touched(event, false))
  useRealtime<{ database_id: string; count: number }>('database_rows.created', (event) => {
    if (event.database_id !== databaseId) return
    markIndexing(databaseId)
    refresher.current?.all()
  })
  // Many rows at once, or people who joined: the names of the people changed too.
  useRealtime<{ database_id: string }>('database_rows.changed', (event) => {
    if (event.database_id !== databaseId) return
    refresher.current?.all()
    refreshPeople(queryClient)
  })
  // After a gap the stream could not replay, anything may have changed.
  useRealtime(RESYNC, () => refresher.current?.all())
}

// --- Imported rows reach search a few minutes later ----------------------------------

/** How long "being indexed" is said after an import: the server gives rows to search within minutes. */
export const INDEXING_MS = 3 * 60_000

const indexingUntil = new Map<string, number>()
const listeners = new Set<() => void>()

/** Notes that rows were just imported into a database. */
export function markIndexing(databaseId: string, now = Date.now()) {
  indexingUntil.set(databaseId, now + INDEXING_MS)
  for (const listener of listeners) listener()
}

export function isIndexing(databaseId: string, now = Date.now()): boolean {
  return (indexingUntil.get(databaseId) ?? 0) > now
}

/** True for a few minutes after rows were imported: they are searchable only once indexed. */
export function useIndexing(databaseId: string): boolean {
  const state = useSyncExternalStore(
    (notify) => {
      listeners.add(notify)
      return () => {
        listeners.delete(notify)
      }
    },
    () => isIndexing(databaseId),
  )
  useEffect(() => {
    if (!state) return
    const left = (indexingUntil.get(databaseId) ?? 0) - Date.now()
    const timer = setTimeout(() => {
      for (const listener of listeners) listener()
    }, left + 50)
    return () => clearTimeout(timer)
  }, [state, databaseId])
  return state
}
