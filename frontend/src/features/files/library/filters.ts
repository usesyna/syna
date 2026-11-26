import type { FileOrigin, FileQuery, FileSort, SortOrder, TypeGroup } from './api'

/** The ledger of upload batches, or every file in one table. */
export type FilesView = 'batches' | 'all'
/** The lenses of the health strip, in the order of the keys 2 to 5 (1 clears). */
export const LENSES = ['used', 'unused', 'copies', 'old', 'large'] as const
export type Lens = (typeof LENSES)[number]
export const TYPE_GROUPS: TypeGroup[] = ['image', 'pdf', 'doc', 'html', 'sheet', 'archive', 'other']
/** Where files come from; `noimport` keeps everything but what was imported. */
export const ORIGINS = ['upload', 'page', 'import', 'noimport'] as const
export type OriginFilter = (typeof ORIGINS)[number]
/** Who uploaded: every agent, every person, or one uploader by its key (`u:…`, `t:…`). */
export type ByFilter = 'agents' | 'people' | string

/** What the Files tab shows, kept in the address so a view can be shared and reloaded. */
export interface FilesFilters {
  view: FilesView
  lens?: Lens
  q: string
  type?: TypeGroup
  by?: ByFilter
  origin?: OriginFilter
  trash: boolean
  sort: FileSort
  order: SortOrder
}

const SORTS: FileSort[] = ['date', 'name', 'size', 'uploader', 'used']

function oneOf<T extends string>(value: string | null, allowed: readonly T[]): T | undefined {
  return allowed.find((item) => item === value)
}

export function readFilters(params: URLSearchParams): FilesFilters {
  return {
    view: params.get('view') === 'all' ? 'all' : 'batches',
    lens: oneOf(params.get('lens'), LENSES),
    q: params.get('q') ?? '',
    type: oneOf(params.get('type'), TYPE_GROUPS),
    by: params.get('uploader') || undefined,
    origin: oneOf(params.get('origin'), ORIGINS),
    trash: params.get('state') === 'trash',
    sort: oneOf(params.get('sort'), SORTS) ?? 'date',
    order: params.get('order') === 'asc' ? 'asc' : 'desc',
  }
}

/** The address of these filters, keeping whatever else the address holds. */
export function writeFilters(params: URLSearchParams, filters: FilesFilters): URLSearchParams {
  const next = new URLSearchParams(params)
  const set = (key: string, value: string | undefined) =>
    value ? next.set(key, value) : next.delete(key)
  set('view', filters.view === 'all' ? 'all' : undefined)
  set('lens', filters.lens)
  set('q', filters.q || undefined)
  set('type', filters.type)
  set('uploader', filters.by)
  set('origin', filters.origin)
  set('state', filters.trash ? 'trash' : undefined)
  set('sort', filters.sort === 'date' ? undefined : filters.sort)
  set('order', filters.order === 'desc' ? undefined : filters.order)
  return next
}

/** Whether anything narrows the files down: then an empty result is "no match", not "no files". */
export function hasFilters(filters: FilesFilters): boolean {
  return Boolean(filters.q.trim() || filters.lens || filters.type || filters.by || filters.origin)
}

function originQuery(origin: OriginFilter | undefined): FileOrigin[] | undefined {
  if (!origin) return undefined
  return origin === 'noimport' ? ['upload', 'page'] : [origin]
}

/** The filters as the API reads them; `q` is the search as typed, already settled. */
export function toQuery(filters: FilesFilters, q: string): FileQuery {
  const by = filters.by
  return {
    q: q.trim() || undefined,
    lens: filters.lens,
    type: filters.type ? [filters.type] : undefined,
    origin: originQuery(filters.origin),
    uploader: by && by !== 'agents' && by !== 'people' ? by : undefined,
    agent: by === 'agents' ? true : by === 'people' ? false : undefined,
    state: filters.trash ? 'trash' : 'live',
  }
}

/** The origins the health strip counts: it follows the origin filter only. */
export function summaryOrigins(filters: FilesFilters): FileOrigin[] | undefined {
  return originQuery(filters.origin)
}
