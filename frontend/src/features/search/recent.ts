// What a person searched for, kept in their own browser only.
const MAX = 6
const keyOf = (workspaceId: string) => `syna.recentSearches.${workspaceId}`

export function recentSearches(workspaceId: string): string[] {
  try {
    const stored = JSON.parse(localStorage.getItem(keyOf(workspaceId)) ?? '[]') as unknown
    return Array.isArray(stored)
      ? stored.filter((value): value is string => typeof value === 'string')
      : []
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
