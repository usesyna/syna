import { useQueries } from '@tanstack/react-query'
import { api, unwrap } from '@/api/client'
import { queryKeys, useWorkspaces } from '@/api/hooks'
import { mirrorPath } from '@/lib/mirrors'
import { paths } from '@/lib/paths'

interface Target {
  item_id: string
  workspace_id: string
  project_id: string
  page_id?: string | null
  whiteboard_id?: string | null
}

// The page route follows a page to its project, so a link made before the
// projects have loaded still lands on the page.
const ANY_PROJECT = '-'

/**
 * Where a result leads: the page or whiteboard it mirrors, or the memory item on its own
 * page. Resolves the slugs of the workspaces and projects the results live in.
 */
export function useTargetLinks(workspaceIds: string[]) {
  const workspaces = useWorkspaces()
  const unique = [...new Set(workspaceIds)]
  const projects = useQueries({
    queries: unique.map((workspaceId) => ({
      queryKey: queryKeys.projects(workspaceId),
      queryFn: () =>
        unwrap(
          api.GET('/api/v1/workspaces/{workspace_id}/projects', {
            params: { path: { workspace_id: workspaceId } },
          }),
        ),
      staleTime: 60_000,
    })),
  })
  const projectSlug = new Map<string, string>()
  for (const result of projects) {
    for (const project of result.data ?? []) projectSlug.set(project.id, project.slug)
  }
  const workspaceSlug = new Map(workspaces.map((workspace) => [workspace.id, workspace.slug]))

  return (target: Target): string | null => {
    const workspace = workspaceSlug.get(target.workspace_id)
    if (!workspace) return null
    const project = projectSlug.get(target.project_id) ?? ANY_PROJECT
    const mirror = mirrorPath(workspace, project, target)
    if (mirror) return mirror
    return paths.memory(workspace, target.item_id)
  }
}
