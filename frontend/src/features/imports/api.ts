import { queryOptions, useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import type { QueryClient } from '@tanstack/react-query'
import { api, isApiError, unwrap } from '@/api/client'
import type { Schemas } from '@/api/client'
import { postForm } from '@/api/upload'

export type Import = Schemas['ImportOut']
export type ImportFormat = Schemas['ImportFormat']
export type ImportState = Schemas['ImportState']
export type ImportIssue = Schemas['ImportIssue']

export const importKeys = {
  all: ['imports'] as const,
  one: (importId: string) => ['imports', 'one', importId] as const,
  project: (projectId: string) => ['imports', 'project', projectId] as const,
}

/** Whether the import is still going, and so worth asking about again. */
export function isRunning(state: ImportState | undefined): boolean {
  return state === 'queued' || state === 'running'
}

/** One import: its analysis, its progress while it runs and its report once done. */
export function importQuery(queryClient: QueryClient, importId: string) {
  return queryOptions({
    queryKey: importKeys.one(importId),
    queryFn: async () => {
      const before = queryClient.getQueryData<Import>(importKeys.one(importId))
      const row = await unwrap(
        api.GET('/api/v1/imports/{import_id}', { params: { path: { import_id: importId } } }),
      )
      if (isRunning(before?.state) && !isRunning(row.state)) {
        // The pages it made are in the tree now, and the list says how it ended.
        void queryClient.invalidateQueries({ queryKey: ['pages'] })
        void queryClient.invalidateQueries({ queryKey: importKeys.project(row.project_id) })
      }
      return row
    },
    // A running import is asked about every second and a half: step and counts move that fast.
    refetchInterval: (query) => (isRunning(query.state.data?.state) ? 1500 : false),
  })
}

export function useImport(importId: string | undefined) {
  const queryClient = useQueryClient()
  return useQuery({ ...importQuery(queryClient, importId ?? ''), enabled: Boolean(importId) })
}

/** The imports of a project that the person started, newest first. */
export function useProjectImports(projectId: string | undefined) {
  return useQuery({
    queryKey: importKeys.project(projectId ?? ''),
    queryFn: () =>
      unwrap(
        api.GET('/api/v1/projects/{project_id}/imports', {
          params: { path: { project_id: projectId! } },
        }),
      ),
    enabled: Boolean(projectId),
    refetchInterval: (query) =>
      query.state.data?.some((row) => isRunning(row.state)) ? 3000 : false,
  })
}

interface CreateImport {
  projectId: string
  file: File
  format: ImportFormat
  parentPageId?: string | null
  onProgress: (fraction: number) => void
  signal: AbortSignal
}

/** Uploads an archive and gets its analysis back. Nothing is created yet. */
export function useCreateImport() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: ({ projectId, file, format, parentPageId, onProgress, signal }: CreateImport) => {
      const body = new FormData()
      body.append('file', file, file.name)
      body.append('format', format)
      if (parentPageId) body.append('parent_page_id', parentPageId)
      return postForm<Import>(`/api/v1/projects/${projectId}/imports`, body, { onProgress, signal })
    },
    onSuccess: (created) => {
      queryClient.setQueryData(importKeys.one(created.id), created)
      void queryClient.invalidateQueries({ queryKey: importKeys.project(created.project_id) })
    },
  })
}

/** Keeps what the server answered, and refreshes the lists that show the import. */
function useStore() {
  const queryClient = useQueryClient()
  return (row: Import) => {
    queryClient.setQueryData(importKeys.one(row.id), row)
    void queryClient.invalidateQueries({ queryKey: importKeys.project(row.project_id) })
  }
}

/**
 * A 409 means another tab or person confirmed, cancelled or changed the import
 * meanwhile: reading it again shows the step it is really at.
 */
function useRefreshOnConflict(importId: string) {
  const queryClient = useQueryClient()
  return (error: unknown) => {
    if (isApiError(error, 409)) {
      void queryClient.invalidateQueries({ queryKey: importKeys.one(importId) })
    }
  }
}

/** Another parent page or level, before the import is confirmed. */
export function useChangeTarget(importId: string) {
  const store = useStore()
  const refresh = useRefreshOnConflict(importId)
  return useMutation({
    mutationFn: (changes: { parent_page_id?: string | null; level_rank?: number }) =>
      unwrap(
        api.PATCH('/api/v1/imports/{import_id}', {
          params: { path: { import_id: importId } },
          body: changes,
        }),
      ),
    onSuccess: store,
    onError: refresh,
  })
}

export function useConfirmImport(importId: string) {
  const store = useStore()
  const refresh = useRefreshOnConflict(importId)
  return useMutation({
    mutationFn: () =>
      unwrap(
        api.POST('/api/v1/imports/{import_id}/confirm', {
          params: { path: { import_id: importId } },
        }),
      ),
    onSuccess: store,
    onError: refresh,
  })
}

export function useCancelImport(importId: string) {
  const store = useStore()
  const refresh = useRefreshOnConflict(importId)
  return useMutation({
    mutationFn: () =>
      unwrap(
        api.POST('/api/v1/imports/{import_id}/cancel', {
          params: { path: { import_id: importId } },
        }),
      ),
    onSuccess: store,
    onError: refresh,
  })
}

export function useUndoImport(importId: string) {
  const queryClient = useQueryClient()
  const store = useStore()
  return useMutation({
    mutationFn: () =>
      unwrap(
        api.POST('/api/v1/imports/{import_id}/undo', { params: { path: { import_id: importId } } }),
      ),
    onSuccess: (row) => {
      store(row)
      // The pages moved to the trash: the tree and the trash change.
      void queryClient.invalidateQueries({ queryKey: ['pages'] })
    },
  })
}
