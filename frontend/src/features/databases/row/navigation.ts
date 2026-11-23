import { InfiniteQueryObserver, useQuery, useQueryClient } from '@tanstack/react-query'
import type { QueryClient } from '@tanstack/react-query'
import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
} from 'react'
import { databaseKeys, rowsQueryOptions } from '../api'
import type { GroupKey, Property, Row } from '../model/types'
import type { QuerySpec } from '../model/viewState'

interface RowViewQuery {
  spec: QuerySpec
  pageSize: number
  group?: GroupKey
}

type ReportRows = (order: number, rows: readonly Row[], query: RowViewQuery | null) => () => void

export const RowNavigationContext = createContext<ReportRows | null>(null)
export const RevealRowContext = createContext<{
  id: string
  seek: boolean
  restoreFocus: boolean
} | null>(null)
export const OpenRowContext = createContext<string | null>(null)

export function useReportRows(
  rows: readonly Row[],
  query: RowViewQuery | null,
  order = 0,
  ready = true,
) {
  const report = useContext(RowNavigationContext)
  const spec = query?.spec
  const pageSize = query?.pageSize
  const group = query?.group
  useEffect(() => {
    if (ready) return report?.(order, rows, spec && pageSize ? { spec, pageSize, group } : null)
  }, [report, order, rows, spec, pageSize, group, ready])
}

const emptyRows: readonly Row[] = []

export function useReportEmptyView(ready: boolean) {
  useReportRows(emptyRows, null, 0, ready)
}

/** Collects the layout's queries in display order, including collapsed and hidden group exclusions. */
export function useViewRowOrder() {
  const [sections, setSections] = useState<
    Map<symbol, { order: number; rows: readonly Row[]; query: RowViewQuery | null }>
  >(() => new Map())
  const reportRows = useCallback<ReportRows>((order, rows, query) => {
    const key = Symbol()
    setSections((previous) => new Map(previous).set(key, { order, rows, query }))
    return () => {
      setSections((previous) => {
        const next = new Map(previous)
        next.delete(key)
        return next
      })
    }
  }, [])
  const view = useMemo(() => {
    const ordered = [...sections.values()].sort((a, b) => a.order - b.order)
    return {
      registered: ordered.length > 0,
      queries: ordered.flatMap(({ query }) => (query ? [query] : [])),
      rowIds: new Set(ordered.flatMap(({ rows }) => rows.map((row) => row.id))),
    }
  }, [sections])
  const viewRef = useRef(view)
  useLayoutEffect(() => {
    viewRef.current = view
  }, [view])
  return { reportRows, queries: view.queries, registered: view.registered, viewRef }
}

export interface RowOrigin {
  databaseId: string
  search: string
  queries: RowViewQuery[]
}

export interface RowPosition {
  index: number
  count: number
  previous: string | undefined
  next: string | undefined
}

const noPosition: RowPosition = { index: -1, count: 0, previous: undefined, next: undefined }

async function resolvePosition(
  client: QueryClient,
  databaseId: string,
  queries: RowViewQuery[],
  rowId: string,
  overlapping: boolean,
  fresh: boolean,
  signal: AbortSignal,
): Promise<RowPosition> {
  let { index, count, previous, next } = noPosition
  let last: string | undefined
  const seen = new Set<string>()
  for (const [sectionIndex, query] of queries.entries()) {
    signal.throwIfAborted()
    const options = rowsQueryOptions(client, databaseId, query.spec, query)
    let { pages } = await client.fetchInfiniteQuery({
      ...options,
      staleTime: fresh ? 0 : options.staleTime,
    })
    if (sectionIndex === 0 && !overlapping) {
      const first = pages[0]
      count =
        queries.length === 1
          ? (first?.total ?? 0)
          : (first?.groups ?? [])
              .filter((group) => queries.some((section) => section.group === group.key))
              .reduce((sum, group) => sum + group.count, 0)
    }

    let processed = 0
    while (true) {
      for (const page of pages.slice(processed)) {
        for (const { id } of page.rows) {
          if (seen.has(id)) continue
          if (index >= 0 && !next) next = id
          if (id === rowId) {
            index = seen.size
            previous = last
          }
          last = id
          seen.add(id)
        }
      }
      if (!pages.at(-1)?.next_cursor || (next && !overlapping)) break
      signal.throwIfAborted()
      processed = pages.length
      // Fetch through the layout's cache so the row can be revealed when the preview closes.
      const observer = new InfiniteQueryObserver(client, options)
      const page = await observer.fetchNextPage({ cancelRefetch: false, throwOnError: true })
      pages = page.data!.pages
    }
    if (next && !overlapping) break
  }
  // A row in several groups occupies only its first position in the view.
  return { index, count: overlapping ? seen.size : count, previous, next }
}

export function useRowPosition(
  databaseId: string | undefined,
  queries: RowViewQuery[] | undefined,
  rowId: string | null,
  properties: Property[] | undefined,
  locationKey?: string,
): RowPosition {
  const client = useQueryClient()
  const groupType = properties?.find((prop) => prop.id === queries?.[0]?.spec.group_by)?.type
  const overlapping =
    Boolean(queries && queries.filter((query) => query.group != null).length > 1) &&
    (groupType === 'multi_select' || groupType === 'person' || groupType === 'relation')
  const position = useQuery({
    queryKey: [
      ...databaseKeys.rowNavigation(databaseId ?? ''),
      queries,
      rowId,
      overlapping,
      locationKey,
    ],
    enabled: Boolean(databaseId && queries?.length && rowId),
    retry: false,
    queryFn: ({ signal }) =>
      resolvePosition(client, databaseId!, queries!, rowId!, overlapping, !!locationKey, signal),
  })
  return position.isSuccess ? position.data : noPosition
}

// The originating history entry has no row in its URL. Remember where to reveal on browser Back.
let lastVisit: { databaseId: string; search: string; rowId: string } | undefined

export function rememberRowVisit(origin: RowOrigin, rowId: string) {
  lastVisit = { databaseId: origin.databaseId, search: origin.search, rowId }
}

export function rowVisitedFrom(databaseId: string, search: string) {
  return lastVisit?.databaseId === databaseId && lastVisit.search === search
    ? lastVisit.rowId
    : undefined
}

function isRowEditing(target: EventTarget | null) {
  return (
    target instanceof Element &&
    Boolean(
      target.closest(
        'input, textarea, select, [contenteditable="true"], [contenteditable="plaintext-only"], [role="textbox"], [role="combobox"], [role="slider"], [role="menu"], [role="listbox"]',
      ),
    )
  )
}

export function leaveRowEditor(event: KeyboardEvent) {
  const target = event.target
  if (
    !(target instanceof HTMLElement) ||
    !target.closest('textarea, input, [contenteditable="true"], [contenteditable="plaintext-only"]')
  )
    return false
  const preview = target.closest<HTMLElement>('[data-row-peek]')
  if (!preview) return false
  event.preventDefault()
  target.blur()
  preview.focus({ preventScroll: true })
  return true
}

export function useRowKeys({
  active,
  step,
  close,
}: {
  active: boolean
  step?: (direction: -1 | 1) => void
  close?: () => void
}) {
  useLayoutEffect(() => {
    if (!active) return
    function onKeyDown(event: KeyboardEvent) {
      if (
        event.defaultPrevented ||
        event.isComposing ||
        event.altKey ||
        event.ctrlKey ||
        event.metaKey ||
        event.shiftKey
      )
        return
      // Open pickers and dialogs take precedence over the row underneath them.
      if (
        event.target instanceof Element &&
        event.target.closest('[role="dialog"]:not([data-row-dialog])')
      )
        return
      if (event.key === 'Escape' && close) {
        if (leaveRowEditor(event) || isRowEditing(event.target)) return
        event.preventDefault()
        close()
        return
      }
      if (isRowEditing(event.target)) return
      if (step && (event.key === 'ArrowUp' || event.key === 'ArrowDown')) {
        event.preventDefault()
        step(event.key === 'ArrowUp' ? -1 : 1)
      }
    }
    window.addEventListener('keydown', onKeyDown)
    return () => window.removeEventListener('keydown', onKeyDown)
  }, [active, step, close])
}
