import { useSyncExternalStore } from 'react'

/*
 * What Settings remembers in this browser: the workspaces and projects used last, to list
 * them first, the page of Settings seen last, where ⌘, returns to, and the address Settings
 * was opened from, where "Back" leads. Nothing here is shared or sent anywhere.
 */

const RECENT_WORKSPACES = 'syna.settings.recentWorkspaces'
const RECENT_PROJECTS = 'syna.settings.recentProjects'
const LAST_PAGE = 'syna.settings.lastPage'
const RETURN_TO = 'syna.settings.returnTo'
const KEEP = 6

function read<T>(storage: () => Storage, key: string, fallback: T): T {
  try {
    const value = storage().getItem(key)
    return value === null ? fallback : (JSON.parse(value) as T)
  } catch {
    return fallback
  }
}

function write(storage: () => Storage, key: string, value: unknown): void {
  try {
    storage().setItem(key, JSON.stringify(value))
  } catch {
    // storage unavailable: Settings simply forgets
  }
}

const local = () => window.localStorage
const session = () => window.sessionStorage

/** Moves `item` to the front of `list`, keeping a few. */
export function pushRecent(list: string[], item: string, keep = KEEP): string[] {
  return [item, ...list.filter((other) => other !== item)].slice(0, keep)
}

export function recentWorkspaces(): string[] {
  return read<string[]>(local, RECENT_WORKSPACES, [])
}

export function rememberRecentWorkspace(slug: string): void {
  write(local, RECENT_WORKSPACES, pushRecent(recentWorkspaces(), slug))
}

/** The slugs of the projects of a workspace used last, the most recent first. */
export function recentProjects(workspace: string): string[] {
  return read<Record<string, string[]>>(local, RECENT_PROJECTS, {})[workspace] ?? []
}

export function rememberRecentProject(workspace: string, project: string): void {
  const all = read<Record<string, string[]>>(local, RECENT_PROJECTS, {})
  write(local, RECENT_PROJECTS, { ...all, [workspace]: pushRecent(all[workspace] ?? [], project) })
}

export function lastSettingsPage(): string | null {
  return read<string | null>(session, LAST_PAGE, null)
}

export function rememberSettingsPage(path: string): void {
  write(session, LAST_PAGE, path)
}

/** The address outside Settings that "Back" returns to. */
export function returnAddress(): string | null {
  return read<string | null>(session, RETURN_TO, null)
}

export function rememberReturnAddress(path: string): void {
  write(session, RETURN_TO, path)
}

// --- The search of Settings: typed in the index, its results replace the page --------

let search = { query: '', focus: 0 }
const listeners = new Set<() => void>()

function publish(next: typeof search) {
  search = next
  for (const listener of listeners) listener()
}

export function setSettingsQuery(query: string): void {
  if (query !== search.query) publish({ ...search, query })
}

let answered = 0

/**
 * Whether the search was asked for and no field has answered yet. A field asks when it appears
 * too: the shortcut may be pressed before Settings is on screen.
 */
export function takeSettingsSearchFocus(): boolean {
  if (answered === search.focus) return false
  answered = search.focus
  return true
}

/** Puts the cursor in the search field, wherever it is on screen. */
export function focusSettingsSearch(): void {
  publish({ ...search, focus: search.focus + 1 })
}

function subscribe(listener: () => void) {
  listeners.add(listener)
  return () => {
    listeners.delete(listener)
  }
}

export function useSettingsQuery(): string {
  return useSyncExternalStore(subscribe, () => search.query)
}

/** Grows each time the search is asked for, with `/` or ⌘, */
export function useSettingsSearchFocus(): number {
  return useSyncExternalStore(subscribe, () => search.focus)
}
