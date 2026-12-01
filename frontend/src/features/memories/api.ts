import {
  keepPreviousData,
  useInfiniteQuery,
  useMutation,
  useQuery,
  useQueryClient,
} from '@tanstack/react-query'
import { useMemo } from 'react'
import { api, unwrap } from '@/api/client'
import type { Schemas } from '@/api/client'
import { useProjects } from '@/api/hooks'
import type { Project, Workspace } from '@/api/hooks'
import { useDebouncedValue } from '@/features/search/api'
import { useMembers } from '@/features/people/api'
import { itemConditions, itemMatch } from './filters'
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
  list: (workspaceId: string, filters: MemoryFilters) =>
    ['memory', 'items', workspaceId, filters] as const,
  item: (itemId: string) => ['memory', 'item', itemId] as const,
  backlinks: (itemId: string) => ['memory', 'item', itemId, 'backlinks'] as const,
  audience: (itemId: string, levelRank: number) =>
    ['memory', 'item', itemId, 'audience', levelRank] as const,
  trash: (workspaceId: string) => ['memory', 'trash', workspaceId] as const,
  review: (workspaceId: string) => ['memory', 'review', workspaceId] as const,
}

/**
 * The memory of a workspace, one page at a time: newest first, or the best matches
 * first while there is a search (after a short pause in typing, so each word is
 * not a request). The level and the text are asked of the server, so they cover
 * everything the person can read, not only what was loaded.
 */
export function useMemoryItems(workspace: Workspace, filters: MemoryFilters, userId?: string) {
  const q = useDebouncedValue((filters.q ?? '').trim(), 300)
  const typed = (filters.q ?? '').trim()
  const serverFilters = { ...filters, q: q || undefined }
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
              ...itemMatch(serverFilters, userId),
              cursor: pageParam,
              limit: PAGE_SIZE,
            },
          },
        }),
      ),
    initialPageParam: undefined as string | undefined,
    getNextPageParam: (page) => page.next_cursor ?? undefined,
    enabled: !waitForProject && (!filters.mine || Boolean(userId)),
    // The list stays while the next one loads, so typing does not flash the page.
    placeholderData: keepPreviousData,
  })
  const items = useMemo(() => query.data?.pages.flatMap((page) => page.items) ?? [], [query.data])
  // The search is still catching up with what was typed, or the results are on their way.
  return { ...query, items, refining: typed !== q || query.isPlaceholderData }
}

function fetchItem(itemId: string) {
  return unwrap(
    api.GET('/api/v1/memory/items/{item_id}', { params: { path: { item_id: itemId } } }),
  )
}

export function useMemoryItem(itemId: string | undefined, inboxVersion?: string) {
  const key = memoryKeys.item(itemId ?? '')
  return useQuery({
    queryKey: inboxVersion ? [...key, 'inbox', inboxVersion] : key,
    queryFn: () => fetchItem(itemId!),
    enabled: Boolean(itemId),
    staleTime: inboxVersion ? 0 : 15_000,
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

export type MoveSelection =
  // A level the items end at least at, as a routing rule asks: none goes down.
  | { item_ids: string[]; level_rank?: number }
  | { filters: ReturnType<typeof itemConditions> }
  | { connection_id: string }

export type MoveScope = { projectId: string; selection: MoveSelection } | { connectionId: string }

export function useMoveImportedItems() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: ({ scope, targetId }: { scope: MoveScope; targetId: string }) => {
      if ('connectionId' in scope) {
        return unwrap(
          api.POST('/api/v1/connections/{connection_id}/memory/items/move', {
            params: { path: { connection_id: scope.connectionId } },
            body: { target_project_id: targetId },
          }),
        )
      }
      return unwrap(
        api.POST('/api/v1/projects/{project_id}/memory/items/move', {
          params: { path: { project_id: scope.projectId } },
          body: { ...scope.selection, target_project_id: targetId },
        }),
      )
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: memoryKeys.all })
      void queryClient.invalidateQueries({ queryKey: ['connections'] })
      void queryClient.invalidateQueries({ queryKey: ['search'] })
    },
  })
}
