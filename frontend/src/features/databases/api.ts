import {
  hashKey,
  infiniteQueryOptions,
  queryOptions,
  replaceEqualDeep,
  useInfiniteQuery,
  useQueries,
  useQuery,
  useQueryClient,
} from '@tanstack/react-query'
import type {
  InfiniteData,
  InvalidateQueryFilters,
  Query,
  QueryClient,
  QueryKey,
  QueryState,
} from '@tanstack/react-query'
import { useMemo } from 'react'
import { keepText, unreached } from '@/features/app/waiting'
import { api, isApiError, unwrap } from '@/api/client'
import type { Schemas } from '@/api/client'
import { guardHistoryAccount } from '@/lib/historyOwner'
import { warnUntilSaved } from '@/lib/leaving'
import type {
  Database,
  DateValue,
  GroupKey,
  Property,
  QueryResult,
  Row,
  RowDetail,
  View,
} from './model/types'
import { groupKeys } from './model/groups'
import type { QuerySpec } from './model/viewState'
import { cellValue } from './model/values'

/** Query keys of the databases domain. Everything starts with 'databases'. */
export const databaseKeys = {
  all: ['databases'] as const,
  detail: (databaseId: string) => ['databases', databaseId, 'detail'] as const,
  rows: (databaseId: string) => ['databases', databaseId, 'rows'] as const,
  rowNavigation: (databaseId: string) => ['databases', databaseId, 'row-navigation'] as const,
  query: (databaseId: string, spec: unknown, group: GroupKey | undefined, size: number) =>
    ['databases', databaseId, 'rows', spec, group === undefined ? '*' : group, size] as const,
  row: (rowId: string) => ['databases', 'row', rowId] as const,
  list: (workspaceId: string) => ['databases', 'list', workspaceId] as const,
  map: (projectId: string) => ['databases', 'map', projectId] as const,
  calculations: (databaseId: string) => ['databases', databaseId, 'calculations'] as const,
  charts: (databaseId: string) => ['databases', databaseId, 'charts'] as const,
  filterSave: (databaseId: string) => ['databases', databaseId, 'filterSave'] as const,
  picker: (databaseId: string, search: string) =>
    ['databases', databaseId, 'picker', search] as const,
  /** The view of a database block in a page: not among the database's own views. */
  blockView: (viewId: string) => ['databases', 'block-view', viewId] as const,
  pagePicker: (databaseId: string, search: string) =>
    ['databases', databaseId, 'page-picker', search] as const,
  mentionPicker: (workspaceId: string, databaseId: string, search: string) =>
    ['databases', databaseId, 'mention-picker', workspaceId, search] as const,
  pageChoice: (databaseId: string, pageId: string) =>
    ['databases', databaseId, 'page-choice', pageId] as const,
}

export function databaseQueryOptions(databaseId: string, { prefetch = false } = {}) {
  return queryOptions({
    queryKey: databaseKeys.detail(databaseId),
    queryFn: (context) =>
      unwrap(
        api.GET('/api/v1/databases/{database_id}', {
          params: { path: { database_id: databaseId } },
          signal: prefetch ? undefined : context.signal,
        }),
      ),
    staleTime: 15_000,
    // The first rows of a synced database arrive in the background.
    refetchInterval: ({ state }) => {
      const source = state.data?.source
      return source && !source.synced_at && !source.problem ? 2_000 : false
    },
  })
}

export function useDatabase(databaseId: string | undefined) {
  return useQuery({
    ...databaseQueryOptions(databaseId ?? ''),
    enabled: Boolean(databaseId),
  })
}

/** The view of a database block in a page, kept apart from the database's own views. */
export function useBlockView(viewId: string, enabled: boolean) {
  return useQuery({
    queryKey: databaseKeys.blockView(viewId),
    queryFn: ({ signal }) =>
      unwrap(
        api.GET('/api/v1/database-views/{view_id}', {
          params: { path: { view_id: viewId } },
          signal,
        }),
      ),
    enabled: enabled && Boolean(viewId),
    retry: false,
    staleTime: 15_000,
  })
}

/**
 * The view a copy of a database block in a page shows: a copy of the block's own view, which
 * belongs to that block alone, or the same view of the database. A view that cannot be read
 * is not shared with the copy, which shows the database's first view: it may be another
 * block's own. A block `moved` (no other block of the page shows its view) keeps a view of
 * this page as it is, and gets a copy of the view of another page.
 */
export async function viewForCopiedBlock(
  queryClient: QueryClient,
  databaseId: string,
  viewId: string,
  pageId: string,
  { moved = false }: { moved?: boolean } = {},
): Promise<string> {
  if (!viewId) return viewId
  const database = queryClient.getQueryData<Database>(databaseKeys.detail(databaseId))
  if (database?.views.some((item) => item.id === viewId)) return viewId
  let view = queryClient.getQueryData<View>(databaseKeys.blockView(viewId))
  if (!view) {
    try {
      view = await unwrap(
        api.GET('/api/v1/database-views/{view_id}', { params: { path: { view_id: viewId } } }),
      )
    } catch (error) {
      if (isApiError(error, 404)) return moved ? viewId : ''
      throw error
    }
  }
  if (!view.page_id || (moved && view.page_id === pageId)) return viewId
  if (view.database_id !== databaseId) return ''
  const copy = await unwrap(
    api.POST('/api/v1/databases/{database_id}/views', {
      params: { path: { database_id: databaseId } },
      body: { name: view.name, layout: view.layout, page_id: pageId, source_view_id: view.id },
    }),
  )
  queryClient.setQueryData(databaseKeys.blockView(copy.id), copy)
  return copy.id
}

/** Databases of the workspace the person can open: the targets a relation can choose. */
export function useWorkspaceDatabases(workspaceId: string, enabled = true) {
  return useQuery({
    queryKey: databaseKeys.list(workspaceId),
    queryFn: () =>
      unwrap(
        api.GET('/api/v1/workspaces/{workspace_id}/databases', {
          params: { path: { workspace_id: workspaceId } },
        }),
      ),
    enabled,
    staleTime: 60_000,
  })
}

export function queryRows(
  databaseId: string,
  body: Schemas['DatabaseQuery'],
  signal?: AbortSignal,
): Promise<QueryResult> {
  return unwrap(
    api.POST('/api/v1/databases/{database_id}/query', {
      params: { path: { database_id: databaseId } },
      body,
      signal,
    }),
  )
}

/** As many queries as one request takes (see `DatabaseQueries`). */
const TOGETHER = 12

interface Waiting {
  body: Schemas['DatabaseQuery']
  signal: AbortSignal
  resolve: (result: QueryResult) => void
  reject: (error: unknown) => void
}

const waiting = new Map<string, Waiting[]>()

async function queryTogether(databaseId: string, asked: Waiting[]) {
  const wanted = asked.filter(({ signal }) => !signal.aborted)
  const alone = ({ body, signal, resolve, reject }: Waiting) =>
    queryRows(databaseId, body, signal).then(resolve, reject)
  if (wanted.length < 2) {
    wanted.forEach((item) => void alone(item))
    return
  }
  try {
    const results = await unwrap(
      api.POST('/api/v1/databases/{database_id}/queries', {
        params: { path: { database_id: databaseId } },
        body: { queries: wanted.map((item) => item.body) },
      }),
    )
    wanted.forEach((item, index) => item.resolve(results[index]!))
  } catch {
    // One that fails fails them all: each asks again, and shows its own error.
    wanted.forEach((item) => void alone(item))
  }
}

/**
 * The rows of one group. The columns of a board, or the sections of a table, ask for theirs
 * at the same moment: they go out together rather than in a request each.
 */
function queryGroup(
  databaseId: string,
  body: Schemas['DatabaseQuery'],
  signal: AbortSignal,
): Promise<QueryResult> {
  return new Promise((resolve, reject) => {
    signal.addEventListener('abort', () => reject(signal.reason as Error), { once: true })
    const queue = waiting.get(databaseId)
    const item = { body, signal, resolve, reject }
    if (queue) {
      queue.push(item)
      return
    }
    waiting.set(databaseId, [item])
    setTimeout(() => {
      const asked = waiting.get(databaseId) ?? []
      waiting.delete(databaseId)
      for (let start = 0; start < asked.length; start += TOGETHER) {
        void queryTogether(databaseId, asked.slice(start, start + TOGETHER))
      }
    })
  })
}

/** Standalone pages of the project of a database that a page property can point at. */
export function linkablePages(
  databaseId: string,
  search: string,
  signal?: AbortSignal,
): Promise<Schemas['DatabaseLinkablePage'][]> {
  return unwrap(
    api.GET('/api/v1/databases/{database_id}/linkable-pages', {
      params: { path: { database_id: databaseId }, query: { q: search, limit: 30 } },
      signal,
    }),
  )
}

/** The pages among `ids` a page property can point at, whatever the first results are. */
export function linkablePagesById(
  databaseId: string,
  ids: string[],
  signal?: AbortSignal,
): Promise<Schemas['DatabaseLinkablePage'][]> {
  return unwrap(
    api.GET('/api/v1/databases/{database_id}/linkable-pages', {
      params: { path: { database_id: databaseId }, query: { ids } },
      signal,
    }),
  )
}

export async function queryPickerRows(
  client: QueryClient,
  databaseId: string,
  body: Schemas['DatabaseQuery'],
  signal: AbortSignal,
) {
  await waitForCellEdits(client, signal, (row) => row.database_id === databaseId)
  return queryRows(databaseId, body, signal)
}

function scopeOf(spec: QuerySpec) {
  // A suspended client leaves filtering to the server, including after another editor repairs it.
  if (spec.filter_suspended) return { view_id: spec.view_id }
  return {
    ...(spec.page_id ? { page_id: spec.page_id } : {}),
    filter: (spec.filter as Record<string, unknown> | null) ?? null,
    ...(spec.narrow?.length ? { narrow: spec.narrow as Record<string, unknown>[] } : {}),
    ...(spec.view_id ? { view_id: spec.view_id, filter_mode: 'replace' as const } : {}),
  }
}

async function refreshViewOnRevision<T extends { filter_revision?: number | null }>(
  queryClient: QueryClient,
  databaseId: string,
  spec: QuerySpec,
  request: Promise<T>,
): Promise<T> {
  const result = await request
  const detailKey = databaseKeys.detail(databaseId)
  const view = queryClient
    .getQueryData<Database>(detailKey)
    ?.views.find((item) => item.id === spec.view_id)
  if (view && result.filter_revision != null && result.filter_revision > view.filter_revision) {
    void queryClient.invalidateQueries({ queryKey: detailKey }, { cancelRefetch: false })
  }
  const own = spec.view_id
    ? queryClient.getQueryData<View>(databaseKeys.blockView(spec.view_id))
    : undefined
  if (own && result.filter_revision != null && result.filter_revision > own.filter_revision) {
    void queryClient.invalidateQueries(
      { queryKey: databaseKeys.blockView(own.id) },
      { cancelRefetch: false },
    )
  }
  return result
}

function queryBody(spec: QuerySpec, group: GroupKey | undefined): Schemas['DatabaseQuery'] {
  return {
    ...scopeOf(spec),
    sorts: spec.sorts,
    group_by: spec.group_by,
    group_dates_by: spec.group_dates_by,
    within: spec.within,
    roots_by: spec.roots_by,
    group: group === undefined || !spec.group_by ? null : { key: group },
    search: spec.search || null,
  }
}

/**
 * The calculations under the columns of a view, over the rows its current filter and
 * search give. The map is the view's saved one, so it is part of the key: choosing a
 * calculation fetches the new numbers, and the same request serves every column,
 * group and board column that asks. Nothing is asked for while no column calculates.
 */
export function useCalculations(
  databaseId: string,
  spec: QuerySpec,
  calculations: Record<string, string>,
  enabled = true,
) {
  const queryClient = useQueryClient()
  const has = Object.keys(calculations).length > 0
  return useQuery({
    queryKey: [...databaseKeys.calculations(databaseId), spec, calculations] as const,
    queryFn: () =>
      refreshViewOnRevision(
        queryClient,
        databaseId,
        spec,
        unwrap(
          api.POST('/api/v1/databases/{database_id}/calculations', {
            params: { path: { database_id: databaseId } },
            body: {
              ...scopeOf(spec),
              search: spec.search || null,
              group_by: spec.group_by,
              group_dates_by: spec.group_dates_by,
              within: spec.within,
              calculations,
            },
          }),
        ),
      ),
    enabled: enabled && has,
    staleTime: 30_000,
    // The numbers of the previous choice stay on screen until the new ones arrive.
    placeholderData: (previous, query) =>
      !spec.filter_suspended && previous && query?.queryKey[1] === databaseId
        ? previous
        : undefined,
  })
}

export function useChart(databaseId: string, spec: QuerySpec, config: unknown) {
  const queryClient = useQueryClient()
  return useQuery({
    queryKey: [...databaseKeys.charts(databaseId), spec, config] as const,
    queryFn: () =>
      refreshViewOnRevision(
        queryClient,
        databaseId,
        spec,
        queryRows(databaseId, { ...queryBody(spec, undefined), chart_only: true }),
      ),
  })
}

export function useChartRows(
  databaseId: string,
  spec: QuerySpec,
  bucket: Schemas['ChartBucketKey'],
) {
  const queryClient = useQueryClient()
  const queryKey = [...databaseKeys.charts(databaseId), spec, bucket, 'rows'] as const
  return useInfiniteQuery({
    queryKey,
    structuralSharing: shareRowPages(queryClient, queryKey),
    queryFn: async ({ pageParam, signal }) => {
      await waitForCellEdits(queryClient, signal, (row) => row.database_id === databaseId)
      return refreshViewOnRevision(
        queryClient,
        databaseId,
        spec,
        queryRows(
          databaseId,
          { ...queryBody(spec, undefined), chart_bucket: bucket, cursor: pageParam },
          signal,
        ),
      )
    },
    initialPageParam: null as string | null,
    getNextPageParam: (last) => last.next_cursor,
  })
}

export interface RowsOptions {
  /** One group of the rows (board column, table section); undefined for all. */
  group?: GroupKey
  pageSize?: number
  enabled?: boolean
  /** When the group was last counted and had no rows: there is nothing to ask for until then. */
  emptyAt?: number
}

const NO_ROWS: InfiniteData<QueryResult, string | null> = {
  pages: [
    {
      rows: [],
      users: [],
      total: 0,
      next_cursor: null,
      groups: null,
      chart: null,
      filter_revision: null,
    },
  ],
  pageParams: [null],
}

export function rowsQueryOptions(
  queryClient: QueryClient,
  databaseId: string,
  spec: QuerySpec,
  options: RowsOptions = {},
) {
  const { group, pageSize = 100 } = options
  const queryKey = databaseKeys.query(databaseId, spec, group, pageSize)
  return infiniteQueryOptions({
    queryKey,
    structuralSharing: shareRowPages(queryClient, queryKey),
    queryFn: async ({ pageParam, signal }) => {
      await waitForCellEdits(queryClient, signal, (row) => row.database_id === databaseId)
      return refreshViewOnRevision(
        queryClient,
        databaseId,
        spec,
        (group === undefined && !spec.within ? queryRows : queryGroup)(
          databaseId,
          { ...queryBody(spec, group), cursor: pageParam, limit: pageSize },
          signal,
        ),
      )
    },
    initialPageParam: null as string | null,
    getNextPageParam: (last) => last.next_cursor,
    staleTime: 30_000,
  })
}

/**
 * The rows of a view, a page at a time. The server only counts and returns
 * rows the reader may open, so totals and groups are safe to show as they are.
 */
export function useRows(databaseId: string, spec: QuerySpec, options: RowsOptions = {}) {
  const queryClient = useQueryClient()
  return useInfiniteQuery({
    ...rowsQueryOptions(queryClient, databaseId, spec, options),
    ...(options.emptyAt ? { initialData: NO_ROWS, initialDataUpdatedAt: options.emptyAt } : {}),
    enabled: options.enabled,
    placeholderData: (previous, query) =>
      // Keep the rows on screen while a new filter or sort loads, but not across databases.
      !spec.filter_suspended && previous && query?.queryKey[1] === databaseId
        ? previous
        : undefined,
  })
}

const SUB_ITEMS_PAGE = 200
const SUB_ITEMS_PAGES = 5

/** The sub-items of the open rows of a table, by row; undefined while they load. */
export function useSubItems(
  databaseId: string,
  spec: QuerySpec,
  parentProperty: string | null,
  open: string[],
): Map<string, Row[] | undefined> {
  const queryClient = useQueryClient()
  // A plain list stays the same object until some data changes, which a Map made here would not.
  const lists = useQueries({
    queries: (parentProperty ? open : []).map((id) => {
      const inside: QuerySpec = { ...spec, within: { property: parentProperty!, key: id } }
      return {
        // The shape and key of any other list of rows, so that edits show in it at once.
        queryKey: databaseKeys.query(databaseId, inside, undefined, SUB_ITEMS_PAGE),
        queryFn: async ({ signal }: { signal: AbortSignal }): Promise<RowPages> => {
          await waitForCellEdits(queryClient, signal, (row) => row.database_id === databaseId)
          const pages: QueryResult[] = []
          let cursor: string | null = null
          do {
            const page: QueryResult = await queryRows(
              databaseId,
              { ...queryBody(inside, undefined), cursor, limit: SUB_ITEMS_PAGE },
              signal,
            )
            pages.push(page)
            cursor = page.next_cursor
          } while (cursor && pages.length < SUB_ITEMS_PAGES)
          return { pages, pageParams: pages.map(() => null) }
        },
        staleTime: 30_000,
      }
    }),
    combine: (results) => results.map((result) => result.data),
  })
  return useMemo(
    () => new Map(lists.map((data, index) => [open[index]!, data && flattenRows(data)])),
    [lists, open],
  )
}

/** Every row of a page list, without the duplicates a moved or created row can leave. */
export function flattenRows(data: InfiniteData<QueryResult> | undefined): Row[] {
  if (!data) return []
  const seen = new Set<string>()
  const rows: Row[] = []
  for (const page of data.pages) {
    for (const row of page.rows) {
      if (seen.has(row.id)) continue
      seen.add(row.id)
      rows.push(row)
    }
  }
  return rows
}

export function fetchRow(rowId: string, signal?: AbortSignal): Promise<RowDetail> {
  return unwrap(
    api.GET('/api/v1/database-rows/{row_id}', { params: { path: { row_id: rowId } }, signal }),
  )
}

export function useRow(rowId: string | undefined | null) {
  const queryClient = useQueryClient()
  return useQuery({
    queryKey: databaseKeys.row(rowId ?? ''),
    queryFn: async ({ signal }) => {
      await waitForCellEdits(queryClient, signal, (row) => row.id === rowId)
      return fetchRow(rowId!, signal)
    },
    enabled: Boolean(rowId),
    staleTime: 10_000,
    retry: (count, error) => !isApiError(error, 404) && count < 2,
  })
}

// --- Cache surgery -----------------------------------------------------------
//
// Edits show at once in every list holding the row; the server's answer then
// replaces the guess, and an error puts the server's state back.

type RowPages = InfiniteData<QueryResult>

function pagingDirection(state: QueryState | undefined) {
  return state?.fetchStatus === 'idle' ? undefined : state?.fetchMeta?.fetchMore?.direction
}

function shareRowPages(client: QueryClient, key: QueryKey) {
  return (oldData: unknown, newData: unknown) => {
    const previous = oldData as RowPages | undefined
    const incoming = newData as RowPages
    const direction = pagingDirection(client.getQueryState(key))
    // Pagination started with a snapshot of the cached pages. Keep any edits made since then.
    if (previous && direction && incoming.pages.length === previous.pages.length + 1) {
      const pages =
        direction === 'forward'
          ? [...previous.pages, incoming.pages.at(-1)!]
          : [incoming.pages[0]!, ...previous.pages]
      return replaceEqualDeep(previous, { ...incoming, pages })
    }
    return replaceEqualDeep(oldData, newData)
  }
}

function rowLists(queryClient: QueryClient, databaseId: string) {
  return queryClient.getQueriesData<RowPages>({ queryKey: databaseKeys.rows(databaseId) })
}

function chartRowLists(queryClient: QueryClient, databaseId: string) {
  return queryClient.getQueriesData<RowPages>({
    queryKey: databaseKeys.charts(databaseId),
    predicate: ({ queryKey }) => queryKey.at(-1) === 'rows',
  })
}

/** Changes one row wherever it is cached. */
export function patchRow(
  queryClient: QueryClient,
  databaseId: string,
  rowId: string,
  change: (row: Row) => Row,
): void {
  for (const [key, data] of [
    ...rowLists(queryClient, databaseId),
    ...chartRowLists(queryClient, databaseId),
  ]) {
    if (!data) continue
    const pages = data.pages.map((page) => patchPageRows(page, rowId, change))
    if (pages.some((page, index) => page !== data.pages[index]))
      queryClient.setQueryData<RowPages>(key, { ...data, pages })
  }
  for (const [key, data] of queryClient.getQueriesData<QueryResult>({
    queryKey: ['databases', databaseId, 'picker'],
  })) {
    if (!data) continue
    const next = patchPageRows(data, rowId, change)
    if (next !== data) queryClient.setQueryData(key, next)
  }
  queryClient.setQueryData<RowDetail>(databaseKeys.row(rowId), (row) =>
    row?.database_id === databaseId ? { ...row, ...change(row) } : row,
  )
}

function patchPageRows(page: QueryResult, rowId: string, change: (row: Row) => Row) {
  const rows = page.rows.map((row) => {
    if (row.id !== rowId) return row
    const next = change(row)
    // Only a query knows the colors of a row: a write answers without, the next query corrects them.
    return next !== row && row.colors && !next.colors ? { ...next, colors: row.colors } : next
  })
  return rows.some((row, index) => row !== page.rows[index]) ? { ...page, rows } : page
}

/** A row of this database that is on screen or was opened, as it was last read. */
export function cachedRow(client: QueryClient, databaseId: string, rowId: string) {
  const detail = client.getQueryData<RowDetail>(databaseKeys.row(rowId))
  let latest: Row | undefined = detail?.database_id === databaseId ? detail : undefined
  for (const [, data] of rowLists(client, databaseId)) {
    for (const page of data?.pages ?? []) {
      const row = page.rows.find((item) => item.id === rowId)
      if (row && (!latest || row.version > latest.version)) latest = row
    }
  }
  return latest
}

/** Takes rows out of every cached list, adjusting the totals and the group counts. */
export function removeRows(queryClient: QueryClient, databaseId: string, rowIds: string[]): void {
  const ids = new Set(rowIds)
  for (const [key, data] of rowLists(queryClient, databaseId)) {
    if (!data) continue
    const removed = data.pages.reduce(
      (sum, page) => sum + page.rows.filter((row) => ids.has(row.id)).length,
      0,
    )
    if (!removed) continue
    const gone = data.pages.flatMap((page) => page.rows.filter((row) => ids.has(row.id)))
    const pages = data.pages.map((page, index) => ({
      ...page,
      rows: page.rows.filter((row) => !ids.has(row.id)),
      total: index === 0 ? Math.max(0, page.total - removed) : page.total,
      groups: page.groups ? adjustGroups(page.groups, gone, key, -1) : page.groups,
    }))
    queryClient.setQueryData<RowPages>(key, { ...data, pages })
  }
  refreshCalculations(queryClient, databaseId)
}

function adjustGroups(
  groups: QueryResult['groups'],
  rows: Row[],
  key: readonly unknown[],
  delta: number,
): QueryResult['groups'] {
  const spec = key[3] as Partial<QuerySpec> | undefined
  const groupBy = spec?.group_by
  if (!groups || !groupBy) return groups
  const counts = new Map<string | null, number>()
  for (const row of rows) {
    for (const item of groupKeys(row.values[groupBy], spec?.group_dates_by)) {
      counts.set(item, (counts.get(item) ?? 0) + 1)
    }
  }
  return groups.map((group) => ({
    ...group,
    count: Math.max(0, group.count + delta * (counts.get(group.key) ?? 0)),
  }))
}

/**
 * Puts a new row into the cached lists it belongs to: those of all rows, and
 * the group lists whose key it carries. It goes before `beforeId`, or last.
 */
export function insertRow(
  queryClient: QueryClient,
  databaseId: string,
  row: Row,
  beforeId: string | null = null,
): void {
  for (const [key, data] of rowLists(queryClient, databaseId)) {
    if (!data || data.pages.length === 0) continue
    if (data.pages.some((page) => page.rows.some((item) => item.id === row.id))) continue
    const spec = key[3] as Partial<QuerySpec> | undefined
    const group = key[4]
    const within = spec?.within
    if (within && !groupKeys(row.values[within.property], within.dates_by).has(within.key)) continue
    if (spec?.roots_by && !groupKeys(row.values[spec.roots_by]).has(null)) continue
    if (group !== '*' && spec?.group_by) {
      if (!groupKeys(row.values[spec.group_by], spec.group_dates_by).has(group as GroupKey))
        continue
    }
    let placed = false
    let pages = data.pages.map((page) => {
      if (!beforeId || placed) return page
      const index = page.rows.findIndex((item) => item.id === beforeId)
      if (index === -1) return page
      placed = true
      return { ...page, rows: [...page.rows.slice(0, index), row, ...page.rows.slice(index)] }
    })
    if (!placed) {
      const last = pages.length - 1
      pages = pages.map((page, index) =>
        index === last ? { ...page, rows: [...page.rows, row] } : page,
      )
    }
    pages = pages.map((page, index) =>
      index === 0
        ? {
            ...page,
            total: page.total + 1,
            groups: page.groups ? adjustGroups(page.groups, [row], key, 1) : page.groups,
          }
        : page,
    )
    queryClient.setQueryData<RowPages>(key, { ...data, pages })
  }
  refreshCalculations(queryClient, databaseId)
}

export async function invalidateRows(queryClient: QueryClient, databaseId: string): Promise<void> {
  refreshCalculations(queryClient, databaseId)
  await Promise.all([
    invalidateRowQueries(queryClient, { queryKey: databaseKeys.rows(databaseId) }),
    queryClient.invalidateQueries({ queryKey: databaseKeys.rowNavigation(databaseId) }),
  ])
}

const refreshAfterPaging = new WeakSet<Query>()

function invalidateRowQueries(client: QueryClient, filters: InvalidateQueryFilters) {
  const cache = client.getQueryCache()
  for (const query of cache.findAll(filters)) {
    const pageFetch = query.promise
    if (!pagingDirection(query.state) || refreshAfterPaging.has(query) || !pageFetch) continue
    refreshAfterPaging.add(query)
    query.invalidate()
    // Give callers loading several pages (such as paste) a chance to request the next one.
    const refresh = () =>
      setTimeout(() => {
        refreshAfterPaging.delete(query)
        if (cache.get(query.queryHash) === query)
          void invalidateRowQueries(client, { queryKey: query.queryKey, exact: true })
      }, 0)
    void pageFetch.then(refresh, refresh)
  }
  return client.invalidateQueries({
    ...filters,
    predicate: (query) => !pagingDirection(query.state) && (filters.predicate?.(query) ?? true),
  })
}

/** Sub-page edits can change filtered-out rows and calculations that use related databases. */
export function invalidateSubpageValues(queryClient: QueryClient): Promise<void> {
  return invalidateRowQueries(queryClient, {
    queryKey: databaseKeys.all,
    predicate: ({ queryKey: [, scope, kind] }) =>
      scope === 'row' || kind === 'rows' || kind === 'row-navigation' || kind === 'calculations',
  })
}

const calculationTimers = new Map<string, ReturnType<typeof setTimeout>>()

/** Reads the calculations again soon: edits in a burst cost one request, not one each. */
export function refreshCalculations(queryClient: QueryClient, databaseId: string): void {
  const pending = calculationTimers.get(databaseId)
  if (pending) clearTimeout(pending)
  calculationTimers.set(
    databaseId,
    setTimeout(() => {
      calculationTimers.delete(databaseId)
      void queryClient.invalidateQueries({ queryKey: databaseKeys.calculations(databaseId) })
      void invalidateRowQueries(queryClient, { queryKey: databaseKeys.charts(databaseId) })
    }, 400),
  )
}

export function invalidateDatabase(queryClient: QueryClient, databaseId: string): Promise<void> {
  return Promise.all([
    queryClient.invalidateQueries({ queryKey: databaseKeys.detail(databaseId) }),
    // The views of blocks in pages follow the schema like the database's own.
    queryClient.invalidateQueries({
      queryKey: ['databases', 'block-view'],
      predicate: (query) => (query.state.data as View | undefined)?.database_id === databaseId,
    }),
  ]).then(() => undefined)
}

// --- Row writes ----------------------------------------------------------------
//
// Writes to one row go out one after the other, each based on the version the
// previous one returned, so fast typing never races itself into a conflict.
// A conflict with someone else reads the row again and writes the same change
// on top of it: the last change to a cell wins, as in a spreadsheet.

interface RowPatch {
  values?: Record<string, unknown>
  title?: string
  icon?: string | null
}

type CellEdit = { row: Row; prop: Property; display: unknown }
type PendingCellEdits = {
  base: Row
  patches: Set<RowPatch>
  done: Promise<void>
  release: () => void
  isCurrent: () => boolean
}

const cellEditsByClient = new WeakMap<QueryClient, Map<string, PendingCellEdits>>()
function taskRowQueries(ids?: ReadonlySet<string>) {
  return {
    predicate: ({ queryKey, state }: { queryKey: readonly unknown[]; state: { data: unknown } }) =>
      queryKey[0] === 'tasks' &&
      queryKey[2] === 'rows' &&
      (!ids ||
        Boolean(
          (state.data as Schemas['TaskFeed'] | undefined)?.tasks?.some((task) => ids.has(task.id)),
        )),
  }
}

export function invalidateTaskRows(client: QueryClient, ids: string[]) {
  return client.invalidateQueries(taskRowQueries(new Set(ids)))
}

function pendingCellEdits(client: QueryClient, rowId: string) {
  const edits = cellEditsByClient.get(client)?.get(rowId)
  return edits?.isCurrent() ? edits : undefined
}

/** An overlapping refetch waits for the local edits before reading the affected rows. */
export async function waitForCellEdits(
  client: QueryClient,
  signal: AbortSignal | undefined,
  matches: (row: Row) => boolean,
) {
  const all = cellEditsByClient.get(client)
  while (all?.size) {
    const pending = [...all.values()].filter((edit) => edit.isCurrent() && matches(edit.base))
    if (!pending.length) break
    await Promise.all(pending.map((edit) => edit.done))
    signal?.throwIfAborted()
  }
}

/** Read queued values even when a second input event arrives before React renders. */
export function localCellValue(client: QueryClient, row: Row, prop: Property) {
  return cellValue(localRow(client, row), prop)
}

function localRow(client: QueryClient, row: Row) {
  const edits = pendingCellEdits(client, row.id)
  return edits ? displayCellEdits(edits, row.version > edits.base.version ? row : edits.base) : row
}

function displayCellEdits(edits: PendingCellEdits, row: Row) {
  for (const patch of edits.patches) row = applyDisplay(row, patch)
  return row
}

function patchTaskRow(client: QueryClient, row: Row, dueProperties?: Property[]) {
  const due =
    dueProperties
      ?.map((prop) => (row.values[prop.id] as DateValue | null)?.start)
      .find((start) => typeof start === 'string' && start.length > 0) ?? null
  for (const [key, feed] of client.getQueriesData<Schemas['TaskFeed']>(taskRowQueries())) {
    if (!feed?.tasks.some((task) => task.id === row.id && task.database_id === row.database_id))
      continue
    client.setQueryData(key, {
      ...feed,
      tasks: feed.tasks.map((task) => {
        if (
          task.id !== row.id ||
          task.database_id !== row.database_id ||
          task.version > row.version
        )
          return task
        const value = task.status && row.values[task.status.property_id]
        const option = task.status?.options.find((item) => item.id === value)
        const previous = task.status_property && row.values[task.status_property]
        return {
          ...task,
          title: row.title,
          version: row.version,
          updated_at: row.updated_at,
          status_name: option?.name ?? null,
          status: task.status && { ...task.status, value: option?.id ?? null },
          previous_status:
            typeof previous === 'boolean' || typeof previous === 'string' ? previous : null,
          due: dueProperties ? due : task.due,
        }
      }),
    })
  }
}

function publishCellEdits(
  client: QueryClient,
  databaseId: string,
  edits: PendingCellEdits,
  touched: RowPatch,
  dueProperties?: Property[],
) {
  const { base } = edits
  const restore: RowPatch = {
    title: touched.title === undefined ? undefined : base.title,
    icon: touched.icon === undefined ? undefined : base.icon,
    values: Object.fromEntries(
      Object.keys(touched.values ?? {}).map((id) => [id, base.values[id]]),
    ),
  }
  const patch = (row: Row) =>
    displayCellEdits(edits, row.version > base.version ? row : applyDisplay(row, restore))
  patchRow(client, databaseId, base.id, patch)
  patchTaskRow(client, patch(base), dueProperties)
}

/** Keep the wire snapshot separate from the values rendered for the queued edits. */
export function beginCellEdits<T extends CellEdit>(
  client: QueryClient,
  databaseId: string,
  changes: T[],
  dueProperties?: Property[],
) {
  const optimistic = beginRowEdits(
    client,
    databaseId,
    changes.map(({ row, prop, display }) => ({
      row,
      patch:
        prop.type === 'title'
          ? { title: String(display ?? '') }
          : { values: { [prop.id]: display } },
    })),
    dueProperties,
  )
  return {
    snapshots: changes.map((change, index) => ({ ...change, row: optimistic.snapshots[index]! })),
    settle: optimistic.settle,
  }
}

/** The page endpoint also edits the title and icon of a database row. */
export function beginRowMetadataEdit(
  client: QueryClient,
  rowId: string,
  databaseId: string | null | undefined,
  patch: Pick<RowPatch, 'title' | 'icon'>,
) {
  const id = databaseId ?? client.getQueryData<RowDetail>(databaseKeys.row(rowId))?.database_id
  const row = id && cachedRow(client, id, rowId)
  if (!row) return
  const isCurrent = guardHistoryAccount(client)
  const optimistic = beginRowEdits(client, row.database_id, [{ row, patch }])
  return (confirmed?: Pick<RowPatch, 'title' | 'icon'>) => {
    optimistic.settle(confirmed)
    if (isCurrent()) {
      void invalidateRows(client, row.database_id)
      void invalidatePickerRows(client, row.database_id)
      if (!client.getQueryData(databaseKeys.row(rowId)))
        void client.invalidateQueries({ queryKey: databaseKeys.row(rowId) })
    }
  }
}

function beginRowEdits(
  client: QueryClient,
  databaseId: string,
  changes: { row: Row; patch: RowPatch }[],
  dueProperties?: Property[],
) {
  let all = cellEditsByClient.get(client)
  if (!all) {
    all = new Map()
    cellEditsByClient.set(client, all)
  }
  const isCurrent = guardHistoryAccount(client)
  const pending = new Map<PendingCellEdits, RowPatch>()
  const snapshots = changes.map(({ row, patch: display }) => {
    let edits = pendingCellEdits(client, row.id)
    if (!edits) {
      let release!: () => void
      const done = new Promise<void>((resolve) => {
        release = resolve
      })
      const latest = cachedRow(client, databaseId, row.id)
      const base = latest && latest.version > row.version ? latest : row
      edits = { base, patches: new Set(), done, release, isCurrent }
      all.set(row.id, edits)
    }
    let patch = pending.get(edits)
    if (!patch) {
      patch = { values: {} }
      edits.patches.add(patch)
      pending.set(edits, patch)
    }
    patch.values = { ...patch.values, ...display.values }
    if (display.title !== undefined) patch.title = display.title
    if (display.icon !== undefined) patch.icon = display.icon
    return row.version === edits.base.version ? edits.base : row
  })
  if (pending.size) {
    void client.cancelQueries({
      queryKey: databaseKeys.rows(databaseId),
      predicate: ({ state }) => !pagingDirection(state),
    })
    void client.cancelQueries({
      queryKey: databaseKeys.charts(databaseId),
      predicate: ({ queryKey, state }) => queryKey.at(-1) === 'rows' && !pagingDirection(state),
    })
    void client.cancelQueries({ queryKey: ['databases', databaseId, 'picker'] })
    void client.cancelQueries(taskRowQueries(new Set(changes.map(({ row }) => row.id))))
  }
  for (const [edits, patch] of pending) {
    void client.cancelQueries({ queryKey: databaseKeys.row(edits.base.id), exact: true })
    publishCellEdits(client, databaseId, edits, patch, dueProperties)
  }
  return {
    snapshots,
    settle(confirmed?: Pick<RowPatch, 'title' | 'icon'>) {
      for (const [edits, patch] of pending) {
        if (confirmed) edits.base = applyDisplay(edits.base, confirmed)
        edits.patches.delete(patch)
        if (isCurrent()) publishCellEdits(client, databaseId, edits, patch, dueProperties)
        if (!edits.patches.size) {
          if (all.get(edits.base.id) === edits) all.delete(edits.base.id)
          edits.release()
        }
      }
    },
  }
}

export function invalidatePickerRows(client: QueryClient, databaseId: string) {
  return client.invalidateQueries({ queryKey: ['databases', databaseId, 'picker'] })
}

/** Publish a confirmed row without peeling off any edits still in the queue. */
export function mergeSpreadsheetRow(
  client: QueryClient,
  databaseId: string,
  row: RowDetail,
  dueProperties?: Property[],
) {
  if (row.database_id !== databaseId) return
  const pending = pendingCellEdits(client, row.id)
  if (pending && pending.base.version <= row.version) pending.base = row
  const merge = (current: Row) => {
    const base = current.version > row.version ? current : { ...current, ...row }
    return pending ? displayCellEdits(pending, base) : base
  }
  patchRow(client, databaseId, row.id, merge)
  if (!client.getQueryData(databaseKeys.row(row.id)))
    client.setQueryData(databaseKeys.row(row.id), merge(row))
  patchTaskRow(client, merge(row), dueProperties)
}

const chains = new Map<string, Promise<unknown>>()
const versions = new Map<string, number>()

function rememberVersion(rowId: string, version: number) {
  versions.set(rowId, Math.max(versions.get(rowId) ?? 0, version))
}

/** The latest version from writes and caches, or -1 for a row this browser has never seen. */
export function knownRowVersion(
  queryClient: QueryClient,
  databaseId: string,
  rowId: string,
): number {
  return cachedVersion(queryClient, databaseId, rowId, -1)
}

function cachedVersion(
  queryClient: QueryClient,
  databaseId: string,
  rowId: string,
  unknownVersion = 0,
): number {
  let version = versions.get(rowId) ?? unknownVersion
  for (const [, data] of rowLists(queryClient, databaseId)) {
    for (const page of data?.pages ?? []) {
      const row = page.rows.find((item) => item.id === rowId)
      if (row) version = Math.max(version, row.version)
    }
  }
  const detail = queryClient.getQueryData<RowDetail>(databaseKeys.row(rowId))
  return detail ? Math.max(version, detail.version) : version
}

/** The values a row shows, merged from the server's answer, keeping what is still on its way. */
function serverRow(row: RowDetail): (current: Row) => Row {
  return (current) => ({
    ...current,
    title: row.title,
    icon: row.icon,
    version: row.version,
    updated_at: row.updated_at,
    updated_by_id: row.updated_by_id,
    created_by_agent: row.created_by_agent,
    updated_by_agent: row.updated_by_agent,
    level_rank: row.level_rank,
    values: { ...row.values },
  })
}

const pendingByRow = new Map<string, { id: number; display: RowPatch }[]>()
let nextPatchId = 1

function applyDisplay(row: Row, patch: RowPatch): Row {
  return {
    ...row,
    title: patch.title ?? row.title,
    icon: patch.icon !== undefined ? patch.icon : row.icon,
    values: { ...row.values, ...(patch.values ?? {}) },
  }
}

/**
 * Writes a change to a row. `display` is how the cells look meanwhile (a
 * relation shows titles, but is written as ids); it defaults to `write`.
 * Pass a checked version for edits that should be refused if the row has changed.
 */
/** What a person typed in a change of a row. */
const wordsOf = ({ title, values }: RowPatch) =>
  [title, ...Object.values(values ?? {})]
    .filter((value) => typeof value === 'string' || typeof value === 'number')
    .join('\n')

export function writeRow(
  queryClient: QueryClient,
  databaseId: string,
  rowId: string,
  write: RowPatch,
  display: RowPatch = write,
  baseVersion?: number,
): Promise<Schemas['DatabaseRowUpdateResult']> {
  const patchId = nextPatchId++
  const pending = pendingByRow.get(rowId) ?? []
  pending.push({ id: patchId, display })
  pendingByRow.set(rowId, pending)
  patchRow(queryClient, databaseId, rowId, (row) => applyDisplay(row, display))

  const send = (baseVersion: number) =>
    unwrap(
      api.PATCH('/api/v1/database-rows/{row_id}', {
        params: { path: { row_id: rowId } },
        body: {
          base_version: baseVersion,
          ...(write.values ? { values: write.values } : {}),
          ...(write.title !== undefined ? { title: write.title } : {}),
          ...(write.icon !== undefined ? { icon: write.icon } : {}),
        },
      }),
    )

  const run = async (): Promise<Schemas['DatabaseRowUpdateResult']> => {
    let result: Schemas['DatabaseRowUpdateResult']
    try {
      try {
        result = await send(baseVersion ?? cachedVersion(queryClient, databaseId, rowId))
      } catch (error) {
        if (baseVersion !== undefined || !isApiError(error, 409)) throw error
        const fresh = await fetchRow(rowId)
        rememberVersion(rowId, fresh.version)
        result = await send(fresh.version)
      }
    } catch (error) {
      settle()
      if (isApiError(error, 404)) {
        // The row went out of reach while the change waited: nothing was written.
        removeRows(queryClient, databaseId, [rowId])
        queryClient.removeQueries({ queryKey: databaseKeys.row(rowId) })
        throw error
      }
      // In the app the words stay on the phone, to be read again in the row.
      if (unreached(error)) void keepText(rowId, wordsOf(write), false).catch(() => {})
      // Put the server's state back.
      void fetchRow(rowId).then(
        (fresh) => {
          rememberVersion(rowId, fresh.version)
          patchRow(queryClient, databaseId, rowId, (row) => replay(serverRow(fresh)(row)))
        },
        () => undefined,
      )
      throw error
    }
    rememberVersion(rowId, result.version)
    settle()
    refreshCalculations(queryClient, databaseId)
    patchRow(queryClient, databaseId, rowId, (row) => replay(serverRow(result)(row)))
    queryClient.setQueryData(databaseKeys.row(rowId), (current: RowDetail | undefined) =>
      current ? { ...current, ...result } : result,
    )
    return result
  }

  function settle() {
    const list = (pendingByRow.get(rowId) ?? []).filter((item) => item.id !== patchId)
    if (list.length) pendingByRow.set(rowId, list)
    else pendingByRow.delete(rowId)
  }

  function replay(row: Row): Row {
    return (pendingByRow.get(rowId) ?? []).reduce(
      (current, item) => applyDisplay(current, item.display),
      row,
    )
  }

  const previous = chains.get(rowId) ?? Promise.resolve()
  const next = previous.then(run, run)
  const tail = next.catch(() => undefined)
  chains.set(rowId, tail)
  warnUntilSaved(tail)
  void tail.then(() => {
    if (chains.get(rowId) === tail) chains.delete(rowId)
  })
  return next
}

/** Whether a row has writes on their way. */
export function hasPendingWrites(): boolean {
  return pendingByRow.size > 0
}

/**
 * Updates a board card's group memberships and places it before `beforeId`
 * in the destination column.
 */
export function relocateRow(
  queryClient: QueryClient,
  databaseId: string,
  previous: Row,
  groupBy: string,
  toKey: GroupKey,
  beforeId: string | null,
  view: QuerySpec,
) {
  const row = localRow(queryClient, previous)
  const before = groupKeys(previous.values[groupBy], view.group_dates_by)
  const after = groupKeys(row.values[groupBy], view.group_dates_by)
  const affected = new Set<string>()
  const viewHash = hashKey([view])
  // The server rechecks membership in the other views using their own filters and search.
  if (before.size !== after.size || [...before].some((key) => !after.has(key))) {
    void invalidateRowQueries(queryClient, {
      queryKey: databaseKeys.rows(databaseId),
      predicate: ({ queryKey }) =>
        (queryKey[3] as QuerySpec | undefined)?.group_by === groupBy &&
        hashKey([queryKey[3]]) !== viewHash,
    })
  }
  for (const [key, data] of rowLists(queryClient, databaseId)) {
    if (!data || !data.pages.length || hashKey([key[3]]) !== viewHash) continue
    const group = key[4] as GroupKey
    const wasMember = before.has(group)
    const isMember = after.has(group)
    let pages = data.pages
    if (group === '*') {
      pages = pages.map((page, index) => ({
        ...page,
        groups:
          index === 0 && page.groups
            ? page.groups.map((item) => ({
                ...item,
                count: Math.max(
                  0,
                  item.count + Number(after.has(item.key)) - Number(before.has(item.key)),
                ),
              }))
            : page.groups,
      }))
    } else if (group === toKey || wasMember !== isMember) {
      const holds = pages.some((page) => page.rows.some((item) => item.id === row.id))
      if (holds) {
        pages = pages.map((page, index) => ({
          ...page,
          rows: page.rows.filter((item) => item.id !== row.id),
          total: index === 0 && !isMember ? Math.max(0, page.total - 1) : page.total,
        }))
      }
      if (isMember) {
        let placed = false
        pages = pages.map((page) => {
          if (placed || !beforeId) return page
          const at = page.rows.findIndex((item) => item.id === beforeId)
          if (at === -1) return page
          placed = true
          return { ...page, rows: [...page.rows.slice(0, at), row, ...page.rows.slice(at)] }
        })
        if (!placed) {
          const last = pages.length - 1
          pages = pages.map((page, index) =>
            index === last ? { ...page, rows: [...page.rows, row] } : page,
          )
        }
        if (!wasMember) {
          pages = pages.map((page, index) =>
            index === 0 ? { ...page, total: page.total + 1 } : page,
          )
        }
      }
    }
    if (pages !== data.pages) {
      affected.add(hashKey(key))
      queryClient.setQueryData<RowPages>(key, { ...data, pages })
    }
  }
  refreshCalculations(queryClient, databaseId)
  // The normal write refresh covers open columns. A rejected move also restores
  // cached columns that were closed or unmounted while the card moved.
  return () =>
    queryClient.refetchQueries({
      queryKey: databaseKeys.rows(databaseId),
      type: 'inactive',
      predicate: (query) => affected.has(query.queryHash),
    })
}
