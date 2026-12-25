import { useCallback, useSyncExternalStore } from 'react'

/*
 * How wide the person keeps the Home of a workspace, in this browser. Without a choice of
 * their own it opens as the pages of the workspace do.
 */

const PREFIX = 'syna.home-width.'
const listeners = new Set<() => void>()
// Without storage, the choice is kept here until the page reloads.
const unsaved = new Map<string, string | null>()

function read(key: string): string | null {
  if (unsaved.has(key)) return unsaved.get(key)!
  try {
    return localStorage.getItem(key)
  } catch {
    return null
  }
}

function write(key: string, value: string | null) {
  try {
    if (value === null) localStorage.removeItem(key)
    else localStorage.setItem(key, value)
    unsaved.delete(key)
  } catch {
    unsaved.set(key, value)
  }
  for (const listener of listeners) listener()
}

function subscribe(listener: () => void) {
  listeners.add(listener)
  window.addEventListener('storage', listener)
  return () => {
    listeners.delete(listener)
    window.removeEventListener('storage', listener)
  }
}

/** Whether the Home is wide, and how to change it. Going back to the default forgets the choice. */
export function useHomeWide(
  userId: string,
  workspaceId: string,
  byDefault: boolean,
): [boolean, (wide: boolean) => void] {
  const key = `${PREFIX}${userId}.${workspaceId}`
  const own = useSyncExternalStore(subscribe, () => read(key))
  const setWide = useCallback(
    (wide: boolean) => write(key, wide === byDefault ? null : wide ? 'wide' : 'narrow'),
    [key, byDefault],
  )
  return [own === null ? byDefault : own === 'wide', setWide]
}
