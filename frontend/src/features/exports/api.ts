import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api, unwrap } from '@/api/client'
import type { Schemas } from '@/api/client'

export type Export = Schemas['ExportOut']
export type ExportStatus = Schemas['ExportStatus']

export const exportKeys = {
  list: (workspaceId: string) => ['exports', workspaceId] as const,
}

/** Whether the export is still being prepared, and so worth asking about again. */
export function isRunning(status: ExportStatus): boolean {
  return status === 'queued' || status === 'running'
}

/** How often to ask about a running export: gently, since nothing pushes its progress. */
export const POLL_MS = 2000

/** Your exports of a workspace, newest first. While one runs the list is asked again. */
export function useExports(workspaceId: string) {
  return useQuery({
    queryKey: exportKeys.list(workspaceId),
    queryFn: () =>
      unwrap(
        api.GET('/api/v1/workspaces/{workspace_id}/exports', {
          params: { path: { workspace_id: workspaceId } },
        }),
      ),
    refetchInterval: (query) =>
      query.state.data?.some((row) => isRunning(row.status)) ? POLL_MS : false,
  })
}

/** Asks for an export of the workspace, or of one project of it. */
export function useRequestExport(workspaceId: string) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (projectId: string | null) =>
      unwrap(
        api.POST('/api/v1/workspaces/{workspace_id}/exports', {
          params: { path: { workspace_id: workspaceId } },
          body: { project_id: projectId },
        }),
      ),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: exportKeys.list(workspaceId) }),
  })
}

/** Where the zip is downloaded from: `download_path` is relative to the API root. */
export function downloadUrl(row: Pick<Export, 'download_path'>): string | null {
  return row.download_path ? `/api/v1${row.download_path}` : null
}

const STAGES = ['pages', 'memory', 'attachments', 'packing'] as const
export type Stage = (typeof STAGES)[number]

/** The stage a running export is in, when it is one the screen has words for. */
export function stageOf(row: Pick<Export, 'stage'>): Stage | null {
  return STAGES.find((stage) => stage === row.stage) ?? null
}

/** The counts that are worth saying, in a fixed order, without the empty ones. */
export function countParts(counts: Export['counts']): [string, number][] {
  return ['pages', 'databases', 'whiteboards', 'memory_items', 'facts', 'attachments']
    .map((key) => [key, counts[key] ?? 0] as [string, number])
    .filter(([, value]) => value > 0)
}
