import { useLinkedWorkspace, useLinkedWorkspaces } from './api'
import type { LinkedNode, LinkedServer } from './api'

/** Addresses here of what is on a linked server. */
export const linkedPaths = {
  home: (server: string) => `/servers/${server}`,
  search: (server: string) => `/servers/${server}/search`,
  notifications: (server: string) => `/servers/${server}/notifications`,
  project: (server: string, workspace: string, project: string) =>
    `/servers/${server}/w/${workspace}/p/${project}`,
  page: (server: string, page: string) => `/servers/${server}/pages/${page}`,
  database: (server: string, database: string) => `/servers/${server}/databases/${database}`,
  node: (server: string, node: Pick<LinkedNode, 'id' | 'kind'>) =>
    node.kind === 'database'
      ? linkedPaths.database(server, node.id)
      : linkedPaths.page(server, node.id),
}

/** An address of the other server itself. Its origin was checked when it was linked. */
export const there = (server: LinkedServer, path = '/') => server.origin + path

/**
 * Where the other server opens a search result that is not a page: by its id alone, which it
 * follows to the workspace and the project.
 */
export const resultThere = (
  server: LinkedServer,
  hit: { item_id: string; whiteboard_id: string | null },
) =>
  there(server, hit.whiteboard_id ? `/whiteboards/${hit.whiteboard_id}` : `/memory/${hit.item_id}`)

/** Where the other server opens a page; its start while its names are not known. */
export function useAddressThere(
  server: LinkedServer,
  place: { workspace_id: string; project_id: string } | undefined,
  pageId: string,
): string {
  const workspaces = useLinkedWorkspaces(server.id).data
  const projects = useLinkedWorkspace(server.id, place?.workspace_id).data?.projects
  const workspace = workspaces?.find((item) => item.id === place?.workspace_id)
  const project = projects?.find((item) => item.id === place?.project_id)
  if (!workspace || !project) return there(server)
  return there(
    server,
    `/w/${encodeURIComponent(workspace.slug)}/p/${encodeURIComponent(project.slug)}/pages/${pageId}`,
  )
}
