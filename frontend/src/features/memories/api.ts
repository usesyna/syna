import { useInfiniteQuery, useQuery, useQueryClient } from '@tanstack/react-query'
import { useMemo } from 'react'
import { api, unwrap } from '@/api/client'
import type { Schemas } from '@/api/client'
import { useProjects } from '@/api/hooks'
import type { Project, Workspace } from '@/api/hooks'
import { useMembers } from '@/features/people/api'
import { matchesText } from './describe'
import { kindQuery } from './filters'
import type { MemoryFilters } from './filters'

export type MemoryItem = Schemas['MemoryItemOut']
export type MemoryDetail = Schemas['MemoryItemDetail']
export type RelatedItem = Schemas['RelatedItem']
export type Backlink = Schemas['PageBacklink']
export type Audience = Schemas['AudienceOut']
export type ReportReason = Schemas['ReportReason']

const PAGE_SIZE = 50

export const memoryKeys = {
  all: ['memory'] as const,
  list: (workspaceId: string, filters: Omit<MemoryFilters, 'q'>) =>
    ['memory', 'items', workspaceId, filters] as const,
  item: (itemId: string) => ['memory', 'item', itemId] as const,
  backlinks: (itemId: string) => ['memory', 'item', itemId, 'backlinks'] as const,
  audience: (itemId: string, levelRank: number) =>
    ['memory', 'item', itemId, 'audience', levelRank] as const,
  trash: (workspaceId: string) => ['memory', 'trash', workspaceId] as const,
  review: (workspaceId: string) => ['memory', 'review', workspaceId] as const,
}

/**
 * The memory of a workspace, newest first, one page at a time.
 *
 * The list endpoint has no text search: `q` only narrows what is already
 * loaded. When search lands, this is the one place to send `q` to it.
 */
export function useMemoryItems(workspace: Workspace, filters: MemoryFilters, userId?: string) {
  const { q, ...serverFilters } = filters
  const project = useProjects(workspace.id).data?.find((item) => item.slug === filters.project)
  const waitForProject = Boolean(filters.project) && !project
  const query = useInfiniteQuery({
    queryKey: memoryKeys.list(workspace.id, serverFilters),
    queryFn: ({ pageParam }) =>
      unwrap(
        api.GET('/api/v1/memory/items', {
          params: {
            query: {
              workspace_id: workspace.id,
              project_id: project?.id,
              ...kindQuery(filters.kind),
              source_type: filters.source,
              verified: filters.verified,
              author_user_id: filters.mine ? userId : undefined,
              cursor: pageParam,
              limit: PAGE_SIZE,
            },
          },
        }),
      ),
    initialPageParam: undefined as string | undefined,
    getNextPageParam: (page) => page.next_cursor ?? undefined,
    enabled: !waitForProject && (!filters.mine || Boolean(userId)),
  })
  const items = useMemo(() => {
    const all = query.data?.pages.flatMap((page) => page.items) ?? []
    // The level filter is applied here: the endpoint filters by everything else.
    const atLevel =
      filters.level === undefined ? all : all.filter((item) => item.level_rank === filters.level)
    return q ? atLevel.filter((item) => matchesText(item, q)) : atLevel
  }, [query.data, filters.level, q])
  return { ...query, items }
}

function fetchItem(itemId: string) {
  return unwrap(
    api.GET('/api/v1/memory/items/{item_id}', { params: { path: { item_id: itemId } } }),
  )
}

export function useMemoryItem(itemId: string | undefined) {
  return useQuery({
    queryKey: memoryKeys.item(itemId ?? ''),
    queryFn: () => fetchItem(itemId!),
    enabled: Boolean(itemId),
    staleTime: 15_000,
  })
}

/** Loads an item before it is opened, on hover or focus, so the panel opens filled. */
export function usePrefetchItem() {
  const queryClient = useQueryClient()
  return (itemId: string) =>
    void queryClient.prefetchQuery({
      queryKey: memoryKeys.item(itemId),
      queryFn: () => fetchItem(itemId),
      staleTime: 15_000,
    })
}

/** The pages that cite an item, among those the reader can open. */
export function useBacklinks(itemId: string) {
  return useQuery({
    queryKey: memoryKeys.backlinks(itemId),
    queryFn: () =>
      unwrap(
        api.GET('/api/v1/memory/items/{item_id}/backlinks', {
          params: { path: { item_id: itemId } },
        }),
      ),
  })
}

/** How many people could read an item at a level. Editors only. */
export function useAudience(itemId: string, levelRank: number | undefined, enabled = true) {
  return useQuery({
    queryKey: memoryKeys.audience(itemId, levelRank ?? -1),
    queryFn: () =>
      unwrap(
        api.GET('/api/v1/memory/items/{item_id}/level-change', {
          params: { path: { item_id: itemId }, query: { level_rank: levelRank! } },
        }),
      ),
    enabled: enabled && levelRank !== undefined,
    staleTime: 30_000,
  })
}

/** Refreshes everything that shows memory after a change. */
export function useInvalidateMemory() {
  const queryClient = useQueryClient()
  return () => queryClient.invalidateQueries({ queryKey: memoryKeys.all })
}

const EDIT_ROLES = new Set(['owner', 'admin', 'editor'])

/** Projects of the workspace the person may write in: editor role or above. */
export function useWritableProjects(workspace: Workspace): Project[] {
  const projects = useProjects(workspace.id).data
  return useMemo(
    () => (projects ?? []).filter((project) => EDIT_ROLES.has(project.role)),
    [projects],
  )
}

/** Whether the person may edit, trash or relevel items of a project. */
export function useCanManage(workspace: Workspace, projectId: string | undefined): boolean {
  const project = useProjects(workspace.id).data?.find((item) => item.id === projectId)
  return project ? EDIT_ROLES.has(project.role) : false
}

/** Names of the members of a workspace by user id, to say who did what. */
export function usePeopleNames(workspace: Workspace): Map<string, string> {
  const members = useMembers(workspace.id).data
  return useMemo(
    () => new Map((members ?? []).map((member) => [member.user_id, member.name])),
    [members],
  )
}

type ListData = { pages: Schemas['MemoryPage'][]; pageParams: unknown[] }

/**
 * Changes what the lists and the detail show before the server answers, and
 * returns a function that puts everything back if it refuses.
 */
export function useOptimisticItem() {
  const queryClient = useQueryClient()
  return async (itemId: string, change: Partial<MemoryItem> | 'remove') => {
    await queryClient.cancelQueries({ queryKey: memoryKeys.all })
    const lists = queryClient.getQueriesData<ListData>({ queryKey: ['memory', 'items'] })
    const detail = queryClient.getQueryData<MemoryDetail>(memoryKeys.item(itemId))
    queryClient.setQueriesData<ListData>({ queryKey: ['memory', 'items'] }, (data) =>
      data
        ? {
            ...data,
            pages: data.pages.map((page) => ({
              ...page,
              items:
                change === 'remove'
                  ? page.items.filter((item) => item.id !== itemId)
                  : page.items.map((item) => (item.id === itemId ? { ...item, ...change } : item)),
            })),
          }
        : data,
    )
    if (detail && change !== 'remove') {
      queryClient.setQueryData(memoryKeys.item(itemId), { ...detail, ...change })
    }
    return () => {
      for (const [key, data] of lists) queryClient.setQueryData(key, data)
      if (detail) queryClient.setQueryData(memoryKeys.item(itemId), detail)
    }
  }
}
