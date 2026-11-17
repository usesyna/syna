import { useInfiniteQuery } from '@tanstack/react-query'
import { api, unwrap } from '@/api/client'
import type { Schemas } from '@/api/client'
import type { Workspace } from '@/api/hooks'
import { memoryKeys } from '@/features/memories/api'

export type ReviewEntry = Schemas['ReviewEntry']
export type Decision = 'approve' | 'reject' | 'resolve' | 'dismiss'

/** The review inbox of the projects the person edits, newest first. */
export function useReviewQueue(workspace: Workspace) {
  return useInfiniteQuery({
    queryKey: memoryKeys.review(workspace.id),
    queryFn: ({ pageParam }) =>
      unwrap(
        api.GET('/api/v1/memory/review', {
          params: { query: { workspace_id: workspace.id, cursor: pageParam, limit: 50 } },
        }),
      ),
    initialPageParam: undefined as string | undefined,
    getNextPageParam: (page) => page.next_cursor ?? undefined,
  })
}

/** A pending fact is approved or rejected; a reported item has its reports closed. */
export function isPendingFact(entry: ReviewEntry): boolean {
  return entry.item.kind === 'fact' && entry.item.review_status === 'pending'
}

/** Safe to approve without reading: every source is readable and unchanged. */
export function isSafeToBulkApprove(entry: ReviewEntry): boolean {
  return (
    isPendingFact(entry) &&
    entry.reports.length === 0 &&
    entry.evidence.length > 0 &&
    entry.evidence.every((evidence) => evidence.state === 'available' && !evidence.changed)
  )
}

/** Sends one decision. Edits of the text go with an approval. */
export async function sendDecision(
  entry: ReviewEntry,
  decision: Decision,
  edit?: { title: string | null; body: string },
) {
  if (decision === 'approve' || decision === 'reject') {
    return unwrap(
      api.POST('/api/v1/memory/items/{item_id}/review', {
        params: { path: { item_id: entry.item.id } },
        body: {
          decision,
          ...(edit ? { title: edit.title || undefined, body: edit.body } : {}),
        },
      }),
    )
  }
  const resolution = decision === 'resolve' ? 'resolved' : 'dismissed'
  for (const report of entry.reports) {
    await unwrap(
      api.POST('/api/v1/memory/reports/{report_id}/resolve', {
        params: { path: { report_id: report.id } },
        body: { resolution },
      }),
    )
  }
}

export async function approveAll(entries: ReviewEntry[]) {
  return unwrap(
    api.POST('/api/v1/memory/review/decisions', {
      body: {
        decisions: entries.map((entry) => ({
          item_id: entry.item.id,
          decision: 'approve' as const,
        })),
      },
    }),
  )
}
