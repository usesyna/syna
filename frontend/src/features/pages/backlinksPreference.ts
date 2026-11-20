import { useCallback, useState } from 'react'

const keyOf = (userId: string) => `syna.backlinksCollapsed.${userId}`

/** Whether this person folded the "Linked from" list away; shown when storage is unavailable. */
export function readBacklinksCollapsed(userId: string): boolean {
  try {
    return localStorage.getItem(keyOf(userId)) === '1'
  } catch {
    return false
  }
}

export function rememberBacklinksCollapsed(userId: string, collapsed: boolean): void {
  try {
    if (collapsed) localStorage.setItem(keyOf(userId), '1')
    else localStorage.removeItem(keyOf(userId))
  } catch {
    // storage unavailable: the choice lasts until the page is reloaded
  }
}

/** The collapsed state of "Linked from" of a person, kept in the browser for every page. */
export function useBacklinksCollapsed(userId: string): [boolean, (collapsed: boolean) => void] {
  const [collapsed, setCollapsed] = useState(() => readBacklinksCollapsed(userId))
  // Someone else signing in on the same browser has a preference of their own.
  const [seen, setSeen] = useState(userId)
  if (seen !== userId) {
    setSeen(userId)
    setCollapsed(readBacklinksCollapsed(userId))
  }
  const set = useCallback(
    (next: boolean) => {
      setCollapsed(next)
      rememberBacklinksCollapsed(userId, next)
    },
    [userId],
  )
  return [collapsed, set]
}
