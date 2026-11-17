import { useSyncExternalStore } from 'react'
import type { ImportFormat } from './api'

/** An import the person wants to keep an eye on while they do something else. */
export interface Follow {
  id: string
  workspaceSlug: string
  projectSlug: string
  projectName: string
  fileName: string
  format: ImportFormat
}

const KEY = 'syna.imports.following'

function read(): Follow[] {
  try {
    const stored = JSON.parse(localStorage.getItem(KEY) ?? '[]') as unknown
    return Array.isArray(stored) ? (stored as Follow[]) : []
  } catch {
    return []
  }
}

let current = read()
const listeners = new Set<() => void>()

function write(next: Follow[]) {
  current = next
  try {
    localStorage.setItem(KEY, JSON.stringify(next))
  } catch {
    // Storage is off: the import is followed until the tab closes.
  }
  for (const listener of listeners) listener()
}

/** Starts following an import: it shows in the dock until it is dismissed. */
export function follow(entry: Follow) {
  if (current.some((item) => item.id === entry.id)) return
  write([...current, entry])
}

export function unfollow(importId: string) {
  if (current.some((item) => item.id === importId)) {
    write(current.filter((item) => item.id !== importId))
  }
}

function subscribe(listener: () => void) {
  listeners.add(listener)
  // Another tab following or dismissing an import.
  const onStorage = (event: StorageEvent) => {
    if (event.key !== KEY) return
    current = read()
    listener()
  }
  window.addEventListener('storage', onStorage)
  return () => {
    listeners.delete(listener)
    window.removeEventListener('storage', onStorage)
  }
}

/** The imports being followed, in the order they were started. */
export function useFollowing(): Follow[] {
  return useSyncExternalStore(subscribe, () => current)
}
