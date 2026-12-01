import { useEffect, useState } from 'react'
import { useMe } from '@/api/hooks'

/** What a reader did: looked at the projects they can open, opened a shared page or database. */
export type Progress = 'browsed' | 'opened'

/** The place is the browser: nothing on the server remembers what a reader opened. */
function key(userId: string, workspaceId: string, what: Progress): string {
  return `syna.setup-${what}.${userId}.${workspaceId}`
}

/** Whether the person did it in this workspace, as of when the guide is drawn. */
export function useProgress(userId: string, workspaceId: string, what: Progress): boolean {
  const [done] = useState(() => {
    try {
      return localStorage.getItem(key(userId, workspaceId, what)) === 'yes'
    } catch {
      return false
    }
  })
  return done
}

/**
 * Notes that the person got here: call it from the screen itself, so it counts on arrival from
 * any entry point and only once that screen has loaded (`when`). A screen that lists several
 * workspaces notes each one it showed.
 */
export function useRecordProgress(workspaceIds: string | string[], what: Progress, when = true) {
  const userId = useMe().data?.user.id
  const ids = JSON.stringify([workspaceIds].flat())
  useEffect(() => {
    if (!when || !userId) return
    try {
      for (const workspaceId of JSON.parse(ids) as string[]) {
        localStorage.setItem(key(userId, workspaceId, what), 'yes')
      }
    } catch {
      // Storage unavailable: the guide cannot tell, and a reader can still do the step again.
    }
  }, [when, userId, ids, what])
}
