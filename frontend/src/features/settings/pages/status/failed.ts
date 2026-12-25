import { useQuery, useQueryClient } from '@tanstack/react-query'
import { statusQuery } from '@/features/admin/api'
import { issuesOf } from '@/features/admin/status'
import type { InstanceStatus } from '@/features/admin/status'

/** The index only shows a dot: a look every few minutes is enough. */
const EVERY = 5 * 60_000

function useCalmStatus(enabled: boolean, select: (status: InstanceStatus) => number): number {
  const queryClient = useQueryClient()
  const status = useQuery({
    ...statusQuery(queryClient),
    enabled,
    staleTime: EVERY,
    refetchInterval: EVERY,
    refetchOnWindowFocus: false,
    retry: false,
    select,
  })
  return enabled ? (status.data ?? 0) : 0
}

const failedJobs = (status: InstanceStatus) => status.failed_jobs.length
const issues = (status: InstanceStatus) => issuesOf(status).length

/** How many jobs of the server failed, at most the 50 it lists. For who runs the server. */
export function useFailedJobsCount(enabled: boolean): number {
  return useCalmStatus(enabled, failedJobs)
}

/** How many things of the server need a look: failed jobs, a stopped worker, a full disk... */
export function useServerIssuesCount(enabled: boolean): number {
  return useCalmStatus(enabled, issues)
}
