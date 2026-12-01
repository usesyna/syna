/** The filters of the memory list, kept in the URL so a filtered view can be shared. */

export const KIND_FILTERS = ['note', 'source', 'fact', 'page'] as const
export type KindFilter = (typeof KIND_FILTERS)[number]

export interface MemoryFilters {
  /** Project slug. */
  project?: string
  kind?: KindFilter
  /** A connector key or ingest, manual, mcp, page. */
  source?: string
  level?: number
  verified?: boolean
  mine?: boolean
  q?: string
}

export function readFilters(params: URLSearchParams): MemoryFilters {
  const kind = params.get('kind')
  const level = params.get('level')
  const verified = params.get('verified')
  return {
    project: params.get('project') || undefined,
    kind: KIND_FILTERS.includes(kind as KindFilter) ? (kind as KindFilter) : undefined,
    source: params.get('source') || undefined,
    level: level !== null && /^\d+$/.test(level) ? Number(level) : undefined,
    verified: verified === 'yes' ? true : verified === 'no' ? false : undefined,
    mine: params.get('mine') === '1' || undefined,
    q: params.get('q') || undefined,
  }
}

/** Writes the filters into a copy of the params, leaving the other params alone. */
export function writeFilters(params: URLSearchParams, filters: MemoryFilters): URLSearchParams {
  const next = new URLSearchParams(params)
  const values: Record<string, string | undefined> = {
    project: filters.project,
    kind: filters.kind,
    source: filters.source,
    level: filters.level === undefined ? undefined : String(filters.level),
    verified: filters.verified === undefined ? undefined : filters.verified ? 'yes' : 'no',
    mine: filters.mine ? '1' : undefined,
    q: filters.q || undefined,
  }
  for (const [key, value] of Object.entries(values)) {
    if (value === undefined) next.delete(key)
    else next.set(key, value)
  }
  return next
}

export function hasFilters(filters: MemoryFilters): boolean {
  return Object.values(filters).some((value) => value !== undefined)
}

/** The kind filter as the list endpoint takes it. */
export function kindQuery(kind: KindFilter | undefined): {
  kind?: 'source' | 'fact' | 'page'
  item_type?: string
} {
  if (kind === 'note') return { kind: 'source', item_type: 'note' }
  return kind ? { kind } : {}
}

/** What the items must be, without the search: what a bulk move selects too. */
export function itemConditions(filters: MemoryFilters, userId?: string) {
  return {
    ...kindQuery(filters.kind),
    source_type: filters.source,
    verified: filters.verified,
    level_rank: filters.level,
    author_user_id: filters.mine ? userId : undefined,
  }
}

/** The query of the paginated list: the conditions and the search. */
export function itemMatch(filters: MemoryFilters, userId?: string) {
  return { ...itemConditions(filters, userId), q: filters.q?.trim() || undefined }
}
