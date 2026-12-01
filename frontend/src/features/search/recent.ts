import { parseOperators } from './params'

// What a person searched for, kept in their own browser only. An entry is replayed as
// typed, its operators (kind:fact) setting filters.
const MAX = 6
const keyOf = (workspaceId: string) => `syna.recentSearches.v2.${workspaceId}`
// Entries saved before typed operators were searched as written. They join the list,
// except one that now reads as operators: it would replay as a different search.
const legacyKeyOf = (workspaceId: string) => `syna.recentSearches.${workspaceId}`

function parse(raw: string | null): string[] {
  const stored = JSON.parse(raw ?? '[]') as unknown
  return Array.isArray(stored)
    ? stored.filter((value): value is string => typeof value === 'string')
    : []
}

/** The values once each, ignoring case, the first kept, at most MAX of them. */
function distinct(values: string[]): string[] {
  const seen = new Set<string>()
  return values
    .filter((value) => {
      const key = value.toLocaleLowerCase()
      if (seen.has(key)) return false
      seen.add(key)
      return true
    })
    .slice(0, MAX)
}

export function recentSearches(workspaceId: string): string[] {
  try {
    const current = parse(localStorage.getItem(keyOf(workspaceId)))
    const legacy = localStorage.getItem(legacyKeyOf(workspaceId))
    if (legacy === null) return current
    const literal = parse(legacy).filter(
      (value) => !Object.keys(parseOperators(value).filters).length,
    )
    const merged = distinct([...current, ...literal])
    // The old list goes only once the merged one is safely stored.
    if (store(workspaceId, merged)) localStorage.removeItem(legacyKeyOf(workspaceId))
    return merged
  } catch {
    return []
  }
}

function store(workspaceId: string, values: string[]): boolean {
  try {
    if (values.length) localStorage.setItem(keyOf(workspaceId), JSON.stringify(values))
    else localStorage.removeItem(keyOf(workspaceId))
    return true
  } catch {
    // storage unavailable: recent searches are a convenience
    return false
  }
}

export function rememberSearch(workspaceId: string, query: string): string[] {
  const value = query.trim().replace(/\s+/g, ' ')
  const current = recentSearches(workspaceId)
  if (!value) return current
  const next = distinct([value, ...current])
  store(workspaceId, next)
  return next
}

export function forgetSearch(workspaceId: string, query?: string): string[] {
  if (query === undefined) {
    try {
      localStorage.removeItem(legacyKeyOf(workspaceId))
    } catch {
      // storage unavailable: nothing was kept
    }
  }
  const next = query === undefined ? [] : recentSearches(workspaceId).filter((v) => v !== query)
  store(workspaceId, next)
  return next
}
