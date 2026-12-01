/** What is searched and how it is narrowed, kept in the URL so a search can be shared. */
import { SOURCE_FILTERS } from '@/features/memories/describe'
import type { MemoryKind, SearchQuery } from './api'

export const KINDS = ['page', 'source', 'fact'] as const satisfies readonly MemoryKind[]
export const DATE_RANGES = ['week', 'month', 'year'] as const
export type DateRange = (typeof DATE_RANGES)[number]

export interface SearchState {
  q: string
  /** Every workspace of the person, said in the address (`scope=all`). */
  all: boolean
  kind?: MemoryKind
  /** A source type, such as jira or page. */
  source?: string
  /** A project id: only this project is searched. */
  project?: string
  /** A workspace id: only this workspace is searched. */
  workspace?: string
  date?: DateRange
  verified: boolean
}

/** What narrows the results; where to search is the scope, chosen apart. */
export type FilterName = 'kind' | 'source' | 'date' | 'verified'
export const FILTERS: FilterName[] = ['kind', 'source', 'date', 'verified']

const DAYS: Record<DateRange, number> = { week: 7, month: 31, year: 366 }

export function readSearch(params: URLSearchParams): SearchState {
  const kind = params.get('kind')
  const date = params.get('date')
  return {
    q: params.get('q') ?? '',
    all: params.get('scope') === 'all',
    kind: KINDS.includes(kind as MemoryKind) ? (kind as MemoryKind) : undefined,
    source: params.get('source') || undefined,
    project: params.get('project') || undefined,
    workspace: params.get('workspace') || undefined,
    date: DATE_RANGES.includes(date as DateRange) ? (date as DateRange) : undefined,
    verified: params.get('verified') === '1',
  }
}

/** Writes the state into a copy of the params, leaving the other params alone. */
export function writeSearch(params: URLSearchParams, state: SearchState): URLSearchParams {
  const next = new URLSearchParams(params)
  const values: Record<string, string | undefined> = {
    q: state.q || undefined,
    scope: state.all ? 'all' : undefined,
    kind: state.kind,
    source: state.source,
    project: state.project,
    workspace: state.workspace,
    date: state.date,
    verified: state.verified ? '1' : undefined,
  }
  for (const [key, value] of Object.entries(values)) {
    if (value === undefined) next.delete(key)
    else next.set(key, value)
  }
  return next
}

export function activeFilters(state: SearchState): FilterName[] {
  return FILTERS.filter((name) => Boolean(state[name]))
}

/**
 * The same search without any filter, in the same place; every filter is named, so that
 * merging it clears them.
 */
export function withoutFilters(state: SearchState): SearchState {
  return {
    q: state.q,
    all: state.all,
    kind: undefined,
    source: undefined,
    project: state.project,
    workspace: state.workspace,
    date: undefined,
    verified: false,
  }
}

/**
 * Whether every workspace the person reads is searched: asked in the address, or by
 * default when the sidebar shows them all and no workspace or project is named.
 */
export function searchesAll(state: SearchState, allByDefault = false): boolean {
  return !state.workspace && !state.project && (state.all || allByDefault)
}

/**
 * Where a search looks, once known: a workspace, a project with the workspace it belongs to,
 * or nothing for every workspace. Each workspace named chooses the model the query goes to.
 */
export interface SearchPlace {
  workspace_id?: string | null
  project_id?: string | null
}

/** The request for the state; dates are rounded to the hour so the cache keeps working. */
export function toQuery(
  state: SearchState,
  place: SearchPlace,
  now = Date.now(),
): SearchQuery | null {
  const q = state.q.trim()
  if (!q) return null
  const hour = 3_600_000
  const since = state.date
    ? new Date(Math.floor(now / hour) * hour - DAYS[state.date] * 86_400_000).toISOString()
    : undefined
  return {
    q,
    workspace_id: place.workspace_id ? [place.workspace_id] : undefined,
    project_id: place.project_id ? [place.project_id] : undefined,
    kind: state.kind ? [state.kind] : undefined,
    source_type: state.source ? [state.source] : undefined,
    since,
    verified: state.verified || undefined,
  }
}

export type OperatorFilters = Partial<Pick<SearchState, 'kind' | 'source' | 'date' | 'verified'>>

const YES = ['yes', 'true', '1']
// The sources the source filter offers: any other name stays in the text.
const SOURCES: readonly string[] = SOURCE_FILTERS

// A word is a run of text with quoted phrases kept whole; an open quote runs to the end.
const TOKEN = /\s+|(?:"[^"]*(?:"|$)|[^\s"])+/g
const OPERATOR = /^(kind|source|date|verified):([^\s"]+)$/i

/** Sets the filter a word names when it is a known operator; says whether it did. */
function takeOperator(word: string, filters: OperatorFilters): boolean {
  const found = OPERATOR.exec(word)
  if (!found) return false
  const name = found[1]!.toLowerCase()
  const value = found[2]!.toLowerCase()
  if (name === 'kind' && KINDS.includes(value as MemoryKind)) filters.kind = value as MemoryKind
  else if (name === 'date' && DATE_RANGES.includes(value as DateRange))
    filters.date = value as DateRange
  else if (name === 'source' && SOURCES.includes(value)) filters.source = value
  else if (name === 'verified' && YES.includes(value)) filters.verified = true
  else return false
  return true
}

/**
 * Pulls typed operators such as `kind:fact`, `source:jira`, `date:month` and
 * `verified:yes` out of the text. Unknown names or values stay in the text, and
 * so does anything inside quotes. Unless `final`, the word at the caret (the last
 * word when no caret is given) is left alone: it may still be being typed.
 */
export function parseOperators(
  text: string,
  final = true,
  caret = text.length,
): { q: string; filters: OperatorFilters } {
  const filters: OperatorFilters = {}
  const out: string[] = []
  let consumed = false
  for (const match of text.matchAll(TOKEN)) {
    const word = match[0]
    const start = match.index
    const typing = !final && caret >= start && caret <= start + word.length && /\S/.test(word)
    if (!typing && takeOperator(word, filters)) {
      consumed = true
      continue
    }
    // Whitespace left next to a removed operator collapses into one space.
    if (consumed && /^\s/.test(word) && /\s$/.test(out[out.length - 1] ?? '')) continue
    out.push(word)
  }
  const q = out.join('').trim()
  return { q: final ? q : q + (/\s$/.test(text) && q ? ' ' : ''), filters }
}

export type OperatorName = 'kind' | 'source' | 'date' | 'verified'

const OPERATOR_VALUES: Record<OperatorName, readonly string[]> = {
  kind: KINDS,
  source: SOURCES,
  date: DATE_RANGES,
  verified: ['yes'],
}

/**
 * The operator being typed at the caret, once its colon is there, with the values that can
 * still complete it and where the word sits in the text.
 */
export function operatorAt(
  text: string,
  caret: number,
): { name: OperatorName; values: string[]; start: number; end: number } | null {
  for (const match of text.matchAll(TOKEN)) {
    const word = match[0]
    const start = match.index
    if (caret < start || caret > start + word.length || !/\S/.test(word)) continue
    const found = /^(kind|source|date|verified):([^\s"]*)$/i.exec(word)
    if (!found) return null
    const name = found[1]!.toLowerCase() as OperatorName
    const typed = found[2]!.toLowerCase()
    const values = OPERATOR_VALUES[name].filter(
      (value) => value.startsWith(typed) && value !== typed,
    )
    return values.length ? { name, values, start, end: start + word.length } : null
  }
  return null
}

/**
 * The query with its filters written back as operators, so a recent search replays them.
 * They go first: an unclosed quote in the query would otherwise swallow them. An operator
 * still in the query (typed, not yet applied) is left out: the filters searched with win.
 */
export function withOperators(state: SearchState): string {
  const { q } = parseOperators(state.q)
  const operators = [
    state.kind && `kind:${state.kind}`,
    state.source && `source:${state.source}`,
    state.date && `date:${state.date}`,
    state.verified && 'verified:yes',
  ]
  return [...operators, q].filter(Boolean).join(' ')
}

/** Typed text as a recent search keeps it, the same way the search screen saves it. */
export function savedSearch(text: string): string {
  const { q, filters } = parseOperators(text)
  return q ? withOperators({ q, all: false, verified: false, ...filters }) : ''
}

/** The search screen params for typed text, its operators as filters. */
export function searchParamsFor(text: string): URLSearchParams {
  const { q, filters } = parseOperators(text)
  return writeSearch(new URLSearchParams(), { q, all: false, verified: false, ...filters })
}
