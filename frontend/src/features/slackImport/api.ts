import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import type { QueryClient } from '@tanstack/react-query'
import { api, isApiError, unwrap } from '@/api/client'
import type { Schemas } from '@/api/client'
import { postForm } from '@/api/upload'

export type SlackImport = Schemas['SlackImportOut']
export type SlackImportSummary = Schemas['SlackImportSummary']
export type SlackAnalysis = Schemas['SlackAnalysisOut']
export type SlackChannel = Schemas['SlackChannelOut']
export type SlackPerson = Schemas['SlackPersonOut']
export type SlackPlace = Schemas['SlackPlace']
export type SlackChoices = Partial<Schemas['SlackChoices']>
type State = Schemas['SlackImportState']

const keys = {
  list: (workspaceId: string) => ['slack-imports', 'workspace', workspaceId] as const,
  one: (importId: string) => ['slack-imports', 'one', importId] as const,
}

/** Whether a job is working on it, and so worth asking about again. */
export function isWorking(state: State | undefined): boolean {
  return state === 'analyzing' || state === 'running' || state === 'removing'
}

export function useSlackImports(workspaceId: string, enabled = true) {
  return useQuery({
    queryKey: keys.list(workspaceId),
    queryFn: () =>
      unwrap(
        api.GET('/api/v1/workspaces/{workspace_id}/slack-imports', {
          params: { path: { workspace_id: workspaceId } },
        }),
      ),
    enabled,
    refetchInterval: (query) =>
      query.state.data?.some((row) => isWorking(row.state)) ? 3000 : false,
  })
}

export function useSlackImport(importId: string) {
  return useQuery({
    queryKey: keys.one(importId),
    queryFn: () =>
      unwrap(
        api.GET('/api/v1/slack-imports/{import_id}', {
          params: { path: { import_id: importId } },
        }),
      ),
    refetchInterval: (query) => (isWorking(query.state.data?.state) ? 1500 : false),
  })
}

interface Create {
  workspaceId: string
  file: File
  onProgress: (fraction: number) => void
  signal: AbortSignal
}

export function useCreateSlackImport() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: ({ workspaceId, file, onProgress, signal }: Create) => {
      const body = new FormData()
      body.append('file', file, file.name)
      return postForm<SlackImport>(`/api/v1/workspaces/${workspaceId}/slack-imports`, body, {
        onProgress,
        signal,
      })
    },
    onSuccess: (row) => keep(queryClient, row),
  })
}

function keep(queryClient: QueryClient, row: SlackImport) {
  queryClient.setQueryData(keys.one(row.id), row)
  void queryClient.invalidateQueries({ queryKey: keys.list(row.workspace_id) })
}

/** A 409 means another tab changed it meanwhile: reading it again shows where it is. */
function useRefreshOnConflict(importId: string) {
  const queryClient = useQueryClient()
  return (error: unknown) => {
    if (isApiError(error, 409)) void queryClient.invalidateQueries({ queryKey: keys.one(importId) })
  }
}

/** Who is who, and which channels: each choice is saved as it is made. */
export function useChooseSlack(importId: string) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationKey: ['slack-imports', 'choose', importId],
    // One after the other: the last answer is the one that counts.
    scope: { id: `slack-import-${importId}` },
    mutationFn: (choices: SlackChoices) =>
      unwrap(
        api.PATCH('/api/v1/slack-imports/{import_id}', {
          params: { path: { import_id: importId } },
          body: { people: {}, channels: {}, ...choices },
        }),
      ),
    onSuccess: (row) => queryClient.setQueryData(keys.one(row.id), row),
    onError: useRefreshOnConflict(importId),
  })
}

export function useConfirmSlack(importId: string) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: () =>
      unwrap(
        api.POST('/api/v1/slack-imports/{import_id}/confirm', {
          params: { path: { import_id: importId } },
        }),
      ),
    onSuccess: (row) => keep(queryClient, row),
    onError: useRefreshOnConflict(importId),
  })
}

export function useCancelSlack(importId: string) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: () =>
      unwrap(
        api.POST('/api/v1/slack-imports/{import_id}/cancel', {
          params: { path: { import_id: importId } },
        }),
      ),
    onSuccess: (row) => keep(queryClient, row),
    onError: useRefreshOnConflict(importId),
  })
}

/** Deletes for good everything an import brought in; any admin may. */
export function useRemoveSlack(workspaceId: string) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (importId: string) =>
      unwrap(
        api.POST('/api/v1/slack-imports/{import_id}/remove', {
          params: { path: { import_id: importId } },
        }),
      ),
    onSettled: (_row, _error, importId) =>
      Promise.all([
        queryClient.invalidateQueries({ queryKey: keys.one(importId) }),
        queryClient.invalidateQueries({ queryKey: keys.list(workspaceId) }),
      ]),
  })
}
