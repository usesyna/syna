import { quoteOperators } from './params'

// What a person searched for, kept in their own browser only. An entry is replayed as
// typed, its operators (kind:fact) setting filters.
const MAX = 6
const keyOf = (workspaceId: string) => `syna.recentSearches.v2.${workspaceId}`
// Entries saved before operators were searched as written: they move over with the words
// that now read as operators quoted, so they still find what they found.
const legacyKeyOf = (workspaceId: string) => `syna.recentSearches.${workspaceId}`

function parse(raw: string | null): string[] {
  const stored = JSON.parse(raw ?? '[]') as unknown
  return Array.isArray(stored)
    ? stored.filter((value): value is string => typeof value === 'string')
    : []
}

export function recentSearches(workspaceId: string): string[] {
  try {
    const legacy = localStorage.getItem(legacyKeyOf(workspaceId))
    if (legacy !== null) {
      localStorage.removeItem(legacyKeyOf(workspaceId))
      if (localStorage.getItem(keyOf(workspaceId)) === null)
        store(workspaceId, parse(legacy).map(quoteOperators))
    }
    return parse(localStorage.getItem(keyOf(workspaceId)))
  } catch {
    return []
  }
}

function store(workspaceId: string, values: string[]): void {
  try {
    if (values.length) localStorage.setItem(keyOf(workspaceId), JSON.stringify(values))
    else localStorage.removeItem(keyOf(workspaceId))
  } catch {
    // storage unavailable: recent searches are a convenience
  }
}

export function rememberSearch(workspaceId: string, query: string): string[] {
  const value = query.trim().replace(/\s+/g, ' ')
  const current = recentSearches(workspaceId)
  if (!value) return current
  const next = [
    value,
    ...current.filter((item) => item.toLocaleLowerCase() !== value.toLocaleLowerCase()),
  ].slice(0, MAX)
  store(workspaceId, next)
  return next
}

export function forgetSearch(workspaceId: string, query?: string): string[] {
  const next = query === undefined ? [] : recentSearches(workspaceId).filter((v) => v !== query)
  store(workspaceId, next)
  return next
}
