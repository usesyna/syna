import { useQuery } from '@tanstack/react-query'
import { api, unwrap } from '@/api/client'
import { automationKeys } from '@/features/automations/api'

export const rowAutomationHistoryKey = (rowId: string) => ['row-automation-history', rowId] as const

export function useDatabaseRules(databaseId: string, enabled: boolean) {
  return useQuery({
    queryKey: [...automationKeys.all, 'database', databaseId],
    queryFn: () =>
      unwrap(
        api.GET('/api/v1/databases/{database_id}/automation-rules', {
          params: { path: { database_id: databaseId } },
        }),
      ),
    enabled,
    refetchInterval: 60_000,
    refetchIntervalInBackground: false,
  })
}

export function useRowAutomationHistory(rowId: string, enabled = true) {
  return useQuery({
    queryKey: rowAutomationHistoryKey(rowId),
    queryFn: () =>
      unwrap(
        api.GET('/api/v1/database-rows/{row_id}/automation-history', {
          params: { path: { row_id: rowId } },
        }),
      ),
    enabled,
  })
}
