import { useContext } from 'react'
import { useWorkspaces } from '@/api/hooks'
import type { Workspace } from '@/api/hooks'
import type { Connection } from '@/features/sources/api'
import { sourcePaths } from '@/features/sources/paths'
import { ShellPageContext } from '@/features/shell/WorkspaceContext'

/**
 * Where the page of a source of the server opens. Who runs the server manages it from any
 * workspace: the one it falls back to when they are in it, otherwise one of theirs. A draft
 * is finished only where its setup chooses projects.
 */
export function useSourceHome() {
  const current = useContext(ShellPageContext)?.workspace
  const workspaces = useWorkspaces()
  const host = [current, ...workspaces].find((item) => item && item.role !== 'guest')
  return (
    connection: Pick<Connection, 'id' | 'state' | 'connector' | 'workspace_id'>,
    tab?: string,
  ): { fallback: Workspace | undefined; href: string | undefined } => {
    const fallback = workspaces.find((item) => item.id === connection.workspace_id)
    const home = fallback ?? host
    if (connection.state === 'draft')
      return {
        fallback,
        href: fallback && sourcePaths.draft(fallback.slug, connection.connector, connection.id),
      }
    return {
      fallback,
      href: home && sourcePaths.connection(home.slug, connection.id, undefined, tab),
    }
  }
}
