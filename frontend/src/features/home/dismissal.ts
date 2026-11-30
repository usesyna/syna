import { useCallback, useState } from 'react'

/** The place is the browser: nothing on the server remembers a hidden checklist. */
function key(userId: string, workspaceId: string): string {
  return `syna.setup-checklist.${userId}.${workspaceId}`
}

export function isDismissed(userId: string, workspaceId: string): boolean {
  try {
    return localStorage.getItem(key(userId, workspaceId)) === 'hidden'
  } catch {
    return false
  }
}

export function dismiss(userId: string, workspaceId: string): void {
  try {
    localStorage.setItem(key(userId, workspaceId), 'hidden')
  } catch {
    // Storage unavailable: it stays hidden until the page reloads.
  }
}

export function restore(userId: string, workspaceId: string): void {
  try {
    localStorage.removeItem(key(userId, workspaceId))
  } catch {
    // Storage unavailable: nothing was kept to begin with.
  }
}

/** Whether the person hid the setup checklist of this workspace, and ways to hide and to bring it back. */
export function useChecklistDismissed(userId: string, workspaceId: string) {
  const [hidden, setHidden] = useState(() => isDismissed(userId, workspaceId))
  const hide = useCallback(() => {
    dismiss(userId, workspaceId)
    setHidden(true)
  }, [userId, workspaceId])
  const show = useCallback(() => {
    restore(userId, workspaceId)
    setHidden(false)
  }, [userId, workspaceId])
  return [hidden, hide, show] as const
}
