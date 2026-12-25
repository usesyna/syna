import { useCallback, useSyncExternalStore } from 'react'

/** The place is the browser: nothing on the server remembers a hidden checklist. */
function key(userId: string, workspaceId: string): string {
  return `syna.setup-checklist.${userId}.${workspaceId}`
}

// Without storage, what was hidden is kept here until the page reloads.
const unsaved = new Map<string, boolean>()
// Every part of the screen that depends on the checklist follows a change at once.
const listeners = new Set<() => void>()

function changed() {
  for (const listener of listeners) listener()
}

export function isDismissed(userId: string, workspaceId: string): boolean {
  // What storage refused to keep wins, even when it can still be read (a full storage).
  const kept = unsaved.get(key(userId, workspaceId))
  if (kept !== undefined) return kept
  try {
    return localStorage.getItem(key(userId, workspaceId)) === 'hidden'
  } catch {
    return false
  }
}

export function dismiss(userId: string, workspaceId: string): void {
  try {
    localStorage.setItem(key(userId, workspaceId), 'hidden')
    unsaved.delete(key(userId, workspaceId))
  } catch {
    unsaved.set(key(userId, workspaceId), true)
  }
  changed()
}

export function restore(userId: string, workspaceId: string): void {
  try {
    localStorage.removeItem(key(userId, workspaceId))
    unsaved.delete(key(userId, workspaceId))
  } catch {
    unsaved.set(key(userId, workspaceId), false)
  }
  changed()
}

function subscribe(listener: () => void) {
  listeners.add(listener)
  return () => {
    listeners.delete(listener)
  }
}

/** Whether the person hid the setup checklist of this workspace, and ways to hide and to bring it back. */
export function useChecklistDismissed(userId: string, workspaceId: string) {
  const hidden = useSyncExternalStore(subscribe, () => isDismissed(userId, workspaceId))
  const hide = useCallback(() => dismiss(userId, workspaceId), [userId, workspaceId])
  const show = useCallback(() => restore(userId, workspaceId), [userId, workspaceId])
  return [hidden, hide, show] as const
}

/** The workspaces, among these, whose first steps this person hid; follows a change at once. */
export function useHiddenChecklists(userId: string, workspaceIds: string[]): string[] {
  const hidden = useSyncExternalStore(
    (listener) => {
      listeners.add(listener)
      return () => {
        listeners.delete(listener)
      }
    },
    () => workspaceIds.filter((id) => isDismissed(userId, id)).join(' '),
  )
  return hidden ? hidden.split(' ') : []
}
