import {
  infiniteQueryOptions,
  queryOptions,
  useInfiniteQuery,
  useQuery,
  useQueryClient,
} from '@tanstack/react-query'
import type { InfiniteData, QueryClient } from '@tanstack/react-query'
import { api, isApiError, unwrap } from '@/api/client'
import type { Schemas } from '@/api/client'
import type { Database, GroupKey, QueryGroup, QueryResult, Row, RowDetail } from './model/types'
import type { QuerySpec } from './model/viewState'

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
  calculations: (databaseId: string) => ['databases', databaseId, 'calculations'] as const,
  charts: (databaseId: string) => ['databases', databaseId, 'charts'] as const,
  filterSave: (databaseId: string) => ['databases', databaseId, 'filterSave'] as const,
  picker: (databaseId: string, search: string) =>
    ['databases', databaseId, 'picker', search] as const,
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
  })
}

export function useDatabase(databaseId: string | undefined) {
  return useQuery({
    ...databaseQueryOptions(databaseId ?? ''),
    enabled: Boolean(databaseId),
  })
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
): Promise<QueryResult> {
  return unwrap(
    api.POST('/api/v1/databases/{database_id}/query', {
      params: { path: { database_id: databaseId } },
      body,
    }),
  )
}

function scopeOf(spec: QuerySpec) {
  // A suspended client leaves filtering to the server, including after another editor repairs it.
  if (spec.filter_suspended) return { view_id: spec.view_id }
  return {
    filter: (spec.filter as Record<string, unknown> | null) ?? null,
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
  return result
}

function queryBody(spec: QuerySpec, group: GroupKey | undefined): Schemas['DatabaseQuery'] {
  return {
    ...scopeOf(spec),
    sorts: spec.sorts,
    group_by: spec.group_by,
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
  return useInfiniteQuery({
    queryKey: [...databaseKeys.charts(databaseId), spec, bucket, 'rows'] as const,
    queryFn: ({ pageParam }) =>
      refreshViewOnRevision(
        queryClient,
        databaseId,
        spec,
        queryRows(databaseId, {
          ...queryBody(spec, undefined),
          chart_bucket: bucket,
          cursor: pageParam,
        }),
      ),
    initialPageParam: null as string | null,
    getNextPageParam: (last) => last.next_cursor,
  })
}

export interface RowsOptions {
  /** One group of the rows (board column, table section); undefined for all. */
  group?: GroupKey
  pageSize?: number
  enabled?: boolean
}

export function rowsQueryOptions(
  queryClient: QueryClient,
  databaseId: string,
  spec: QuerySpec,
  options: RowsOptions = {},
) {
  const { group, pageSize = 100 } = options
  return infiniteQueryOptions({
    queryKey: databaseKeys.query(databaseId, spec, group, pageSize),
    queryFn: ({ pageParam }) =>
      refreshViewOnRevision(
        queryClient,
        databaseId,
        spec,
        queryRows(databaseId, { ...queryBody(spec, group), cursor: pageParam, limit: pageSize }),
      ),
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
    enabled: options.enabled,
    placeholderData: (previous, query) =>
      // Keep the rows on screen while a new filter or sort loads, but not across databases.
      !spec.filter_suspended && previous && query?.queryKey[1] === databaseId
        ? previous
        : undefined,
  })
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

export function fetchRow(rowId: string): Promise<RowDetail> {
  return unwrap(api.GET('/api/v1/database-rows/{row_id}', { params: { path: { row_id: rowId } } }))
}

export function useRow(rowId: string | undefined | null) {
  return useQuery({
    queryKey: databaseKeys.row(rowId ?? ''),
    queryFn: () => fetchRow(rowId!),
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

function rowLists(queryClient: QueryClient, databaseId: string) {
  return queryClient.getQueriesData<RowPages>({ queryKey: databaseKeys.rows(databaseId) })
}

/** Changes one row wherever it is cached. */
export function patchRow(
  queryClient: QueryClient,
  databaseId: string,
  rowId: string,
  change: (row: Row) => Row,
): void {
  for (const [key, data] of rowLists(queryClient, databaseId)) {
    if (!data) continue
    let touched = false
    const pages = data.pages.map((page) => {
      if (!page.rows.some((row) => row.id === rowId)) return page
      touched = true
      return { ...page, rows: page.rows.map((row) => (row.id === rowId ? change(row) : row)) }
    })
    if (touched) queryClient.setQueryData<RowPages>(key, { ...data, pages })
  }
  queryClient.setQueryData<RowDetail>(databaseKeys.row(rowId), (row) =>
    row ? ({ ...row, ...change(row) } as RowDetail) : row,
  )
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

function groupItemKey(item: unknown): string {
  return item && typeof item === 'object' && 'id' in item ? String(item.id) : String(item)
}

function groupKeys(value: unknown): Set<GroupKey> {
  return new Set(
    Array.isArray(value)
      ? value.length
        ? value.map(groupItemKey)
        : [null]
      : [value == null ? null : String(value)],
  )
}

function adjustGroups(
  groups: QueryResult['groups'],
  rows: Row[],
  key: readonly unknown[],
  delta: number,
): QueryResult['groups'] {
  const spec = key[3] as { group_by?: string | null } | undefined
  const groupBy = spec?.group_by
  if (!groups || !groupBy) return groups
  const counts = new Map<string | null, number>()
  for (const row of rows) {
    for (const item of groupKeys(row.values[groupBy])) {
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
    const spec = key[3] as { group_by?: string | null } | undefined
    const group = key[4]
    if (group !== '*' && spec?.group_by) {
      if (!groupKeys(row.values[spec.group_by]).has(group as GroupKey)) continue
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
    queryClient.invalidateQueries({ queryKey: databaseKeys.rows(databaseId) }),
    queryClient.invalidateQueries({ queryKey: databaseKeys.rowNavigation(databaseId) }),
  ])
}

/** Sub-page edits can change filtered-out rows and calculations that use related databases. */
export function invalidateSubpageValues(queryClient: QueryClient): Promise<void> {
  return queryClient.invalidateQueries({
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
      void queryClient.invalidateQueries({ queryKey: databaseKeys.charts(databaseId) })
    }, 400),
  )
}

export function invalidateDatabase(queryClient: QueryClient, databaseId: string): Promise<void> {
  return queryClient.invalidateQueries({ queryKey: databaseKeys.detail(databaseId) })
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
  row: Row,
  groupBy: string,
  toKey: GroupKey,
  beforeId: string | null,
): void {
  const before = groupKeys(previous.values[groupBy])
  const after = groupKeys(row.values[groupBy])
  for (const [key, data] of rowLists(queryClient, databaseId)) {
    if (!data || !data.pages.length) continue
    const spec = key[3] as { group_by?: string | null } | undefined
    const group = key[4] as GroupKey
    const wasMember = before.has(group)
    const isMember = after.has(group)
    let pages = data.pages
    if (spec?.group_by !== groupBy) {
      pages = pages.map((page) => ({
        ...page,
        rows: page.rows.map((item) => (item.id === row.id ? row : item)),
      }))
    } else if (group === '*') {
      pages = pages.map((page, index) => ({
        ...page,
        rows: page.rows.map((item) => (item.id === row.id ? row : item)),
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
    } else if (group !== toKey && wasMember === isMember) {
      pages = pages.map((page) => ({
        ...page,
        rows: page.rows.map((item) => (item.id === row.id ? row : item)),
      }))
    } else {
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
    queryClient.setQueryData<RowPages>(key, { ...data, pages })
  }
  refreshCalculations(queryClient, databaseId)
}

/** The value a row takes when it moves from one group of a property to another. */
export function groupValue(
  type: string,
  current: unknown,
  fromKey: GroupKey,
  destination: QueryGroup,
): unknown {
  const { key, relation } = destination
  if (type === 'select' || type === 'status') return key
  const list = Array.isArray(current) ? current : []
  const without = list.filter((item) => groupItemKey(item) !== fromKey)
  if (key === null) return type === 'relation' ? without : []
  if (without.some((item) => groupItemKey(item) === key)) return without
  return [...without, relation ?? key]
}
