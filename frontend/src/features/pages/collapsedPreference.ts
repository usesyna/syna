import { useCallback, useState } from 'react'

/**
 * A fold a person chooses for a list under the pages, kept in the browser for every page:
 * one key per person, a shown list when storage is unavailable.
 */
export function collapsedPreference(prefix: string) {
  const keyOf = (userId: string) => `${prefix}.${userId}`

  function read(userId: string): boolean {
    try {
      return localStorage.getItem(keyOf(userId)) === '1'
    } catch {
      return false
    }
  }

  function remember(userId: string, collapsed: boolean): void {
    try {
      if (collapsed) localStorage.setItem(keyOf(userId), '1')
      else localStorage.removeItem(keyOf(userId))
    } catch {
      // storage unavailable: the choice lasts until the page is reloaded
    }
  }

  function useCollapsed(userId: string): [boolean, (collapsed: boolean) => void] {
    const [collapsed, setCollapsed] = useState(() => read(userId))
    // Someone else signing in on the same browser has a preference of their own.
    const [seen, setSeen] = useState(userId)
    if (seen !== userId) {
      setSeen(userId)
      setCollapsed(read(userId))
    }
    const set = useCallback(
      (next: boolean) => {
        setCollapsed(next)
        remember(userId, next)
      },
      [userId],
    )
    return [collapsed, set]
  }

  return { read, remember, useCollapsed }
}
