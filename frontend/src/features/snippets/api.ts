import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api, unwrap } from '@/api/client'
import type { Schemas } from '@/api/client'
import { isGuest } from '@/features/guests/access'
import { useCurrentWorkspace } from '@/features/shell/WorkspaceContext'

export type Snippet = Schemas['SnippetOut']

const snippetsKey = (workspaceId: string) => ['snippets', workspaceId] as const

/** The person's own snippets, then those of the workspace. Guests have none. */
export function useSnippets() {
  const workspace = useCurrentWorkspace()
  return useQuery({
    queryKey: snippetsKey(workspace.id),
    queryFn: () =>
      unwrap(
        api.GET('/api/v1/workspaces/{workspace_id}/snippets', {
          params: { path: { workspace_id: workspace.id } },
        }),
      ),
    enabled: !isGuest(workspace),
    staleTime: 60_000,
  })
}

export function useSaveSnippet(snippetId: string | null) {
  const workspace = useCurrentWorkspace()
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: ({ scope, ...body }: Schemas['SnippetIn'] & { scope: Snippet['scope'] }) =>
      unwrap(
        snippetId
          ? api.PUT('/api/v1/workspaces/{workspace_id}/snippets/{snippet_id}', {
              params: { path: { workspace_id: workspace.id, snippet_id: snippetId } },
              body,
            })
          : api.POST('/api/v1/workspaces/{workspace_id}/snippets', {
              params: { path: { workspace_id: workspace.id } },
              body: { ...body, scope },
            }),
      ),
    onSettled: () => queryClient.invalidateQueries({ queryKey: snippetsKey(workspace.id) }),
  })
}

export function useDeleteSnippet() {
  const workspace = useCurrentWorkspace()
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (snippetId: string) =>
      unwrap(
        api.DELETE('/api/v1/workspaces/{workspace_id}/snippets/{snippet_id}', {
          params: { path: { workspace_id: workspace.id, snippet_id: snippetId } },
        }),
      ),
    onSettled: () => queryClient.invalidateQueries({ queryKey: snippetsKey(workspace.id) }),
  })
}
