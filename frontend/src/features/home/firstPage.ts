import { useCallback, useState } from 'react'

/** The place is the browser: nothing on the server says where the guide had the person write. */
function key(userId: string, workspaceId: string): string {
  return `syna.setup-first-page.${userId}.${workspaceId}`
}

function read(userId: string, workspaceId: string): string | null {
  try {
    return localStorage.getItem(key(userId, workspaceId))
  } catch {
    return null
  }
}

/**
 * The project of the page this person wrote from the guide, for them and this workspace: where
 * the first question reads. Null when no page came from here, and the question then reads the
 * whole workspace.
 */
export function useFirstPage(userId: string, workspaceId: string) {
  const [projectId, setProjectId] = useState(() => read(userId, workspaceId))
  const remember = useCallback(
    (project: string) => {
      setProjectId(project)
      try {
        localStorage.setItem(key(userId, workspaceId), project)
      } catch {
        // Storage unavailable: the question reads the workspace once the page is reloaded.
      }
    },
    [userId, workspaceId],
  )
  return [projectId, remember] as const
}
