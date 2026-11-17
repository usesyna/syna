// Only ids are kept in the browser: titles are content, so they are fetched
// again, with the access check, whenever they are shown.
const MAX = 8
const keyOf = (workspaceId: string) => `syna.recentPages.${workspaceId}`

export function recentPageIds(workspaceId: string): string[] {
  try {
    const stored = JSON.parse(localStorage.getItem(keyOf(workspaceId)) ?? '[]') as unknown
    return Array.isArray(stored) ? stored.filter((id): id is string => typeof id === 'string') : []
  } catch {
    return []
  }
}

export function rememberPage(workspaceId: string, pageId: string): void {
  const ids = [pageId, ...recentPageIds(workspaceId).filter((id) => id !== pageId)].slice(0, MAX)
  try {
    localStorage.setItem(keyOf(workspaceId), JSON.stringify(ids))
  } catch {
    // storage unavailable: recents are a convenience
  }
}
