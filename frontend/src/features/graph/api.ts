import { useInfiniteQuery } from '@tanstack/react-query'
import { useEffect, useMemo, useState } from 'react'
import { api, unwrap } from '@/api/client'
import type { Schemas } from '@/api/client'
import { mergePages } from './model'

export type GraphOverview = Schemas['GraphOverview']
export type GraphNeighbourhood = Schemas['GraphNeighbourhood']

/**
 * The overview loads whole up to this many nodes, in one request: the least connected beyond it
 * wait for "Show all". Measured on a laptop: 2,500 nodes and 6,000 edges come in about 0.3 s,
 * are laid out in about 1.5 s off the main thread and draw at 60 frames a second.
 */
export const OVERVIEW_CEILING = 2500
/** The cluster view only counts the links between projects: the most connected nodes are enough. */
export const CLUSTER_LIMIT = 100
export const NEIGHBOUR_LIMIT = 50

/** How many nodes the first request of the overview asks for: the clusters need only a few. */
export function overviewLimit(projectId: string): number {
  return projectId ? OVERVIEW_CEILING : CLUSTER_LIMIT
}

export const graphKeys = {
  overview: (workspaceId: string, projectId: string) =>
    ['graph', workspaceId, 'overview', projectId || 'all'] as const,
  node: (workspaceId: string, nodeId: string, depth: number) =>
    ['graph', workspaceId, 'node', nodeId, depth] as const,
}

/**
 * The graph of the workspace or of one project, and the clusters: the whole of it up to
 * {@link OVERVIEW_CEILING} nodes, and the rest, a page after the other, once `showAll` is called.
 */
export function useOverview(workspaceId: string, projectId: string, enabled = true) {
  const query = useInfiniteQuery({
    queryKey: graphKeys.overview(workspaceId, projectId),
    initialPageParam: 0,
    queryFn: ({ pageParam }) =>
      unwrap(
        api.GET('/api/v1/workspaces/{workspace_id}/graph', {
          params: {
            path: { workspace_id: workspaceId },
            query: {
              project_id: projectId || undefined,
              limit: overviewLimit(projectId),
              offset: pageParam,
            },
          },
        }),
      ),
    getNextPageParam: (last) => {
      const next = last.offset + last.nodes.length
      return last.nodes.length > 0 && next < last.total_nodes ? next : undefined
    },
    enabled,
    staleTime: 30_000,
  })
  const merged = useMemo(() => mergePages(query.data?.pages ?? []), [query.data])
  const first = query.data?.pages[0]
  // "Show all" holds for this graph only, and loads every remaining page without another click.
  const scope = `${workspaceId}:${projectId}`
  const [allFor, setAllFor] = useState<string | null>(null)
  const all = allFor === scope
  const { hasNextPage, isFetchingNextPage, fetchNextPage, isError } = query
  useEffect(() => {
    if (all && hasNextPage && !isFetchingNextPage && !isError) void fetchNextPage()
  }, [all, hasNextPage, isFetchingNextPage, isError, fetchNextPage])
  return {
    query,
    ...merged,
    clusters: first?.clusters ?? [],
    total: first?.total_nodes ?? 0,
    showAll: () => setAllFor(scope),
    loadingAll: all && Boolean(hasNextPage),
  }
}

/** A node and its neighbours (and theirs, with depth 2), a page of neighbours at a time. */
export function useNeighbourhood(workspaceId: string, nodeId: string | null, depth: 1 | 2) {
  const query = useInfiniteQuery({
    queryKey: graphKeys.node(workspaceId, nodeId ?? '', depth),
    initialPageParam: 0,
    queryFn: ({ pageParam }) =>
      unwrap(
        api.GET('/api/v1/workspaces/{workspace_id}/graph/nodes/{node_id}', {
          params: {
            path: { workspace_id: workspaceId, node_id: nodeId! },
            query: { depth, limit: NEIGHBOUR_LIMIT, offset: pageParam },
          },
        }),
      ),
    getNextPageParam: (last) => {
      const next = last.offset + last.limit
      return next < last.total_neighbours ? next : undefined
    },
    enabled: Boolean(nodeId),
    staleTime: 30_000,
  })
  const merged = useMemo(() => mergePages(query.data?.pages ?? []), [query.data])
  const last = query.data?.pages.at(-1)
  return {
    query,
    ...merged,
    center: query.data?.pages[0]?.center ?? null,
    totalNeighbours: last?.total_neighbours ?? 0,
    // Some neighbours of neighbours were left out of the last page.
    truncated: query.data?.pages.some((page) => page.truncated) ?? false,
  }
}
