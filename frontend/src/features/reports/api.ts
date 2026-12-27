import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api, isApiError, unwrap } from '@/api/client'
import type { Schemas } from '@/api/client'

export type Report = Schemas['ContentReportOut']
export type Reason = Schemas['ContentReportReason']

/** What is reported. A person is reported in a workspace where one meets them. */
export interface ReportTarget {
  kind: Schemas['ReportedKind']
  id: string
  workspaceId?: string
}

/** Who a report would reach, before it is written. */
export function useReportOptions({ kind, id, workspaceId }: ReportTarget) {
  return useQuery({
    queryKey: ['reports', 'options', kind, id, workspaceId ?? null],
    queryFn: () =>
      unwrap(
        api.GET('/api/v1/reports/options', {
          params: { query: { kind, target_id: id, workspace_id: workspaceId } },
        }),
      ),
    staleTime: 0,
    gcTime: 0,
  })
}

export function useSendReport() {
  return useMutation({
    mutationFn: (body: Schemas['ContentReportIn']) => unwrap(api.POST('/api/v1/reports', { body })),
  })
}

export function useReport(id: string) {
  return useQuery({
    queryKey: ['reports', id],
    queryFn: () =>
      unwrap(api.GET('/api/v1/reports/{report_id}', { params: { path: { report_id: id } } })),
    retry: (count, error) => !isApiError(error, 404) && count < 2,
    staleTime: 0,
  })
}

/** Removes what was reported, if asked, with the action it already has; then closes the report. */
export function useCloseReport(report: Report) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: async ({ remove }: { remove: boolean }) => {
      if (remove) await removeReported(report)
      try {
        await unwrap(
          api.POST('/api/v1/reports/{report_id}/close', {
            params: { path: { report_id: report.id } },
          }),
        )
      } catch (error) {
        // The report ends with a comment that leaves nothing behind.
        if (!remove || !isApiError(error, 404)) throw error
      }
    },
    onSuccess: () => {
      for (const key of ['inbox', 'notifications', 'comments', 'pages'])
        void queryClient.invalidateQueries({ queryKey: [key] })
    },
  })
}

async function removeReported({ kind, target_id: id }: Report): Promise<void> {
  try {
    if (kind === 'message')
      await unwrap(
        api.DELETE('/api/v1/messages/{message_id}', { params: { path: { message_id: id } } }),
      )
    else if (kind === 'comment')
      await unwrap(
        api.DELETE('/api/v1/comments/{comment_id}', { params: { path: { comment_id: id } } }),
      )
    else if (kind === 'page')
      await unwrap(api.DELETE('/api/v1/pages/{page_id}', { params: { path: { page_id: id } } }))
  } catch (error) {
    // Somebody else removed it a moment ago.
    if (!isApiError(error, 404)) throw error
  }
}
