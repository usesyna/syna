import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api, unwrap } from '@/api/client'

const homeKey = (projectId: string) => ['project-home', projectId]

/** The page a project opens on, for whoever can read it; null for its overview. */
export function useProjectHome(projectId: string | undefined) {
  return useQuery({
    queryKey: homeKey(projectId ?? ''),
    queryFn: ({ signal }) =>
      unwrap(
        api.GET('/api/v1/projects/{project_id}/home', {
          params: { path: { project_id: projectId! } },
          signal,
        }),
      ).then((home) => home.page_id),
    enabled: projectId !== undefined,
  })
}

export function useChooseProjectHome(projectId: string) {
  const client = useQueryClient()
  return useMutation({
    mutationFn: (pageId: string | null) =>
      unwrap(
        api.PUT('/api/v1/projects/{project_id}/home', {
          params: { path: { project_id: projectId } },
          body: { page_id: pageId },
        }),
      ),
    onSuccess: (home) => client.setQueryData(homeKey(projectId), home.page_id),
  })
}
