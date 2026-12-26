import { useInfiniteQuery, useQuery } from '@tanstack/react-query'
import { api, unwrap } from '@/api/client'
import type { Schemas } from '@/api/client'
import type { Workspace } from '@/api/hooks'
import { memoryKeys } from '@/features/memories/api'
import { projectActivityEdited } from '@/features/projects/activityEvents'

export type ReviewEntry = Schemas['ReviewEntry']
export type Decision = 'approve' | 'reject' | 'resolve' | 'dismiss'
export type ReviewEdit = { title: string | null; body: string; reviewRevision: string | null }

export const reviewKeys = {
  /** Every review count: refreshed after each decision. */
  counts: ['memory', 'review-count'] as const,
  count: (workspaceId: string, projectId: string | undefined) =>
    ['memory', 'review-count', workspaceId, projectId ?? 'all'] as const,
}

/** The review inbox of the projects the person edits, or of one project, newest first. */
export function useReviewQueue(workspace: Workspace, projectId?: string) {
  return useInfiniteQuery({
    queryKey: [...memoryKeys.review(workspace.id), projectId ?? 'all'],
    queryFn: ({ pageParam }) =>
      unwrap(
        api.GET('/api/v1/memory/review', {
          params: {
            query: {
              workspace_id: workspace.id,
              project_id: projectId,
              cursor: pageParam,
              limit: 50,
            },
          },
        }),
      ),
    initialPageParam: undefined as string | undefined,
    getNextPageParam: (page) => page.next_cursor ?? undefined,
  })
}

/** How many entries wait in the review inbox of the workspace, or of one project. */
export function useReviewCount(workspaceId: string, projectId?: string, enabled = true) {
  return useQuery({
    queryKey: reviewKeys.count(workspaceId, projectId),
    queryFn: async () =>
      (
        await unwrap(
          api.GET('/api/v1/memory/review/count', {
            params: { query: { workspace_id: workspaceId, project_id: projectId } },
          }),
        )
      ).count,
    enabled,
    staleTime: 30_000,
  })
}

/** A pending fact is approved or rejected; a reported item has its reports closed. */
export function isPendingFact(entry: ReviewEntry): boolean {
  return entry.item.kind === 'fact' && entry.item.review_status === 'pending'
}

/** Safe to approve without reading: every source is readable, unchanged and not a scan. */
export function isSafeToBulkApprove(entry: ReviewEntry): boolean {
  return (
    isPendingFact(entry) &&
    !entry.item.evidence_changed &&
    !entry.item.evidence_lost &&
    entry.reports.length === 0 &&
    entry.evidence.length > 0 &&
    entry.evidence.every(
      (evidence) => evidence.state === 'available' && !evidence.changed && !evidence.from_scan,
    )
  )
}

export function currentSafeSelection(
  selection: ReviewEntry[],
  queue: ReviewEntry[],
): ReviewEntry[] {
  const eligible = new Map(
    queue.filter(isSafeToBulkApprove).map(({ item }) => [item.id, item.review_revision]),
  )
  return selection.filter(({ item }) => eligible.get(item.id) === item.review_revision)
}

/** Sends one decision. Edits of the text go with an approval. */
export async function sendDecision(entry: ReviewEntry, decision: Decision, edit?: ReviewEdit) {
  if (decision === 'approve' || decision === 'reject') {
    const fact = await unwrap(
      api.POST('/api/v1/memory/items/{item_id}/review', {
        params: { path: { item_id: entry.item.id } },
        body: {
          decision,
          ...(decision === 'approve'
            ? { review_revision: edit ? edit.reviewRevision : entry.item.review_revision }
            : {}),
          ...(edit ? { title: edit.title, body: edit.body } : {}),
        },
      }),
    )
    if (decision === 'approve') projectActivityEdited(fact.project_id)
    return fact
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
  const result = await unwrap(
    api.POST('/api/v1/memory/review/decisions', {
      body: {
        safe_only: true,
        decisions: entries.map((entry) => ({
          item_id: entry.item.id,
          decision: 'approve' as const,
          review_revision: entry.item.review_revision,
        })),
      },
    }),
  )
  const projects = new Set((result.results ?? []).map((outcome) => outcome.item?.project_id))
  for (const projectId of projects) if (projectId) projectActivityEdited(projectId)
  return result
}
