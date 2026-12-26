import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useCallback } from 'react'
import { api, unwrap } from '@/api/client'
import type { Schemas } from '@/api/client'
import { isGuest } from '@/features/guests/access'
import { useCurrentWorkspace } from '@/features/shell/WorkspaceContext'

export type Snippet = Schemas['SnippetOut']

const snippetsKey = (workspaceId: string) => ['snippets', workspaceId] as const

const snippetsQuery = (workspaceId: string) => ({
  queryKey: snippetsKey(workspaceId),
  queryFn: () =>
    unwrap(
      api.GET('/api/v1/workspaces/{workspace_id}/snippets', {
        params: { path: { workspace_id: workspaceId } },
      }),
    ),
  staleTime: 60_000,
})

/** The person's own snippets, then those of the workspace. Guests have none. */
export function useSnippets() {
  const workspace = useCurrentWorkspace()
  return useQuery({ ...snippetsQuery(workspace.id), enabled: !isGuest(workspace) })
}

// A slash menu opens without its snippets rather than late.
const MENU_WAIT_MS = 800

/** Reads the snippets once a slash menu asks for them: most pages are opened only to be read. */
export function useFindSnippets(): () => Promise<Snippet[]> {
  const workspace = useCurrentWorkspace()
  const queryClient = useQueryClient()
  return useCallback(async () => {
    if (isGuest(workspace)) return []
    const late = new Promise<Snippet[]>((resolve) => setTimeout(resolve, MENU_WAIT_MS, []))
    const found = queryClient.fetchQuery(snippetsQuery(workspace.id)).catch(() => [])
    return Promise.race([found, late])
  }, [workspace, queryClient])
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
