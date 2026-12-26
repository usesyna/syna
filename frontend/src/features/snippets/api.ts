import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useCallback, useEffect } from 'react'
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

// A slash menu opens without its snippets rather than late: who types "/image" and Enter in one
// go must find the menu, not a new line.
const MENU_WAIT_MS = 150

/**
 * Finds the snippets for a slash menu. They are read when somebody starts to write in the
 * editor, since most pages are opened only to be read, so that the first menu has them.
 */
export function useFindSnippets(editor: { isFocused: () => boolean }): () => Promise<Snippet[]> {
  const workspace = useCurrentWorkspace()
  const queryClient = useQueryClient()
  const read = useCallback(
    async () =>
      isGuest(workspace)
        ? []
        : queryClient.fetchQuery(snippetsQuery(workspace.id)).catch((): Snippet[] => []),
    [workspace, queryClient],
  )

  useEffect(() => {
    const begin = () => {
      if (editor.isFocused()) void read()
    }
    // The editor knows it has the focus after the event that gives it.
    const focused = () => void setTimeout(begin)
    begin()
    document.addEventListener('focusin', focused)
    return () => document.removeEventListener('focusin', focused)
  }, [editor, read])

  return useCallback(() => {
    const late = new Promise<Snippet[]>((resolve) => setTimeout(resolve, MENU_WAIT_MS, []))
    return Promise.race([read(), late])
  }, [read])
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
