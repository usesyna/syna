import { useCallback, useState } from 'react'

/** The place is the browser: nothing on the server remembers what a reader opened. */
function key(userId: string, workspaceId: string): string {
  return `syna.setup-browsed.${userId}.${workspaceId}`
}

/** Whether the person went to look at what was shared with them, and a way to note it. */
export function useBrowsed(userId: string, workspaceId: string) {
  const [browsed, setBrowsed] = useState(() => {
    try {
      return localStorage.getItem(key(userId, workspaceId)) === 'yes'
    } catch {
      return false
    }
  })
  const markBrowsed = useCallback(() => {
    try {
      localStorage.setItem(key(userId, workspaceId), 'yes')
    } catch {
      // Storage unavailable: it counts until the page reloads.
    }
    setBrowsed(true)
  }, [userId, workspaceId])
  return [browsed, markBrowsed] as const
}
