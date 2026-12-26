import { useInfiniteQuery, useQuery } from '@tanstack/react-query'
import { api, unwrap } from '@/api/client'
import type { Schemas } from '@/api/client'

export type Contradiction = Schemas['ContradictionOut']
export type ContradictionDecision = Schemas['ContradictionResolve']
export type Resolution = ContradictionDecision['resolution']
export type ContradictionStatus = 'open' | 'resolved'

export const contradictionKeys = {
  all: ['memory', 'contradictions'] as const,
  list: (
    workspaceId: string | undefined,
    projectId: string | undefined,
    status: ContradictionStatus,
  ) => ['memory', 'contradictions', workspaceId ?? 'all', projectId ?? 'all', status] as const,
  count: (workspaceId: string | undefined, projectId: string | undefined) =>
    ['memory', 'contradictions', 'count', workspaceId ?? 'all', projectId ?? 'all'] as const,
}

/**
 * Facts and other sources that disagree, when the person can read both: the open ones they can resolve,
 * or the decisions taken on them, newest first.
 */
export function useContradictions(
  workspaceId: string | undefined,
  projectId: string | undefined,
  status: ContradictionStatus,
  enabled = true,
) {
  return useInfiniteQuery({
    queryKey: contradictionKeys.list(workspaceId, projectId, status),
    queryFn: ({ pageParam }) =>
      unwrap(
        api.GET('/api/v1/memory/contradictions', {
          params: {
            query: {
              workspace_id: workspaceId,
              project_id: projectId,
              status,
              resolvable: status === 'open',
              cursor: pageParam,
              limit: 50,
            },
          },
        }),
      ),
    initialPageParam: undefined as string | undefined,
    getNextPageParam: (page) => page.next_cursor ?? undefined,
    enabled,
  })
}

/** One pair the person can read, open or decided, wherever it is in the queue. */
export function useContradiction(id: string | undefined) {
  return useQuery({
    queryKey: [...contradictionKeys.all, 'one', id ?? ''] as const,
    queryFn: () =>
      unwrap(
        api.GET('/api/v1/memory/contradictions/{contradiction_id}', {
          params: { path: { contradiction_id: id! } },
        }),
      ),
    enabled: Boolean(id),
  })
}

/**
 * The pairs of one fact the person can read: the open ones, or the decisions taken on
 * them as they read now (one on wording edited since no longer says how they relate),
 * newest first. A page: all of them only when it has no next cursor.
 */
export function useFactContradictions(itemId: string | undefined, status: ContradictionStatus) {
  return useQuery({
    queryKey: [...contradictionKeys.all, 'fact', itemId ?? '', status] as const,
    queryFn: () =>
      unwrap(
        api.GET('/api/v1/memory/contradictions', {
          params: {
            query: { item_id: itemId, status, current_only: status === 'resolved', limit: 5 },
          },
        }),
      ),
    enabled: Boolean(itemId),
  })
}

/** How many open contradictions the person can resolve, up to 100. */
export function useContradictionCount(
  workspaceId: string | undefined,
  projectId?: string,
  enabled = true,
) {
  return useQuery({
    queryKey: contradictionKeys.count(workspaceId, projectId),
    queryFn: async () =>
      (
        await unwrap(
          api.GET('/api/v1/memory/contradictions/count', {
            params: { query: { workspace_id: workspaceId, project_id: projectId } },
          }),
        )
      ).count,
    enabled,
    staleTime: 30_000,
  })
}

export function resolveContradiction(id: string, decision: ContradictionDecision) {
  return unwrap(
    api.POST('/api/v1/memory/contradictions/{contradiction_id}/resolve', {
      params: { path: { contradiction_id: id } },
      body: decision,
    }),
  )
}

/** Undoes the last decision on a pair, which is open again. */
export function reopenContradiction(id: string) {
  return unwrap(
    api.POST('/api/v1/memory/contradictions/{contradiction_id}/reopen', {
      params: { path: { contradiction_id: id } },
    }),
  )
}

/** The i18next context of a pair: facts by default, or sources when one is something else. */
export function wording(pair: Contradiction): 'source' | undefined {
  return pair.facts.every((fact) => fact.item.kind === 'fact') ? undefined : 'source'
}

/** Decided that the two do not contradict each other: both, without saying when each holds. */
export function isNoConflict(pair: Contradiction): boolean {
  return pair.resolution === 'both' && !pair.first_context && !pair.second_context
}

/** What a fact says, in one line: its title when it has one, else its text. */
export function statement(fact: Contradiction['facts'][number]): string {
  return (fact.item.title ?? '').trim() || fact.body.trim()
}
