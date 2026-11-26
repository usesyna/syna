import {
  keepPreviousData,
  useInfiniteQuery,
  useMutation,
  useQuery,
  useQueryClient,
} from '@tanstack/react-query'
import { useEffect, useState } from 'react'
import { api, unwrap } from '@/api/client'
import type { Schemas } from '@/api/client'

export type SearchHit = Schemas['SearchHitOut']
export type SearchResults = Schemas['SearchPage']
export type SearchFacet = Schemas['FacetOut']
export type Suggestion = Schemas['SuggestionOut']
export type SearchIndexStatus = Schemas['SearchIndexStatus']
export type MemoryKind = Schemas['MemoryKind']

const PAGE_SIZE = 20

/** What the search endpoint takes, besides the cursor. */
export interface SearchQuery {
  q: string
  workspace_id?: string[]
  project_id?: string[]
  kind?: MemoryKind[]
  source_type?: string[]
  since?: string
  verified?: boolean
}

export const searchKeys = {
  all: ['search'] as const,
  results: (query: SearchQuery) => ['search', 'results', query] as const,
  suggest: (query: SuggestQuery) => ['search', 'suggest', query] as const,
  status: (workspaceId: string) => ['search', 'status', workspaceId] as const,
}

/**
 * Results of a search, a page at a time. The previous results stay on screen
 * while the next query runs, and a request that a newer one replaced is cancelled.
 */
export function useSearch(query: SearchQuery | null) {
  return useInfiniteQuery({
    queryKey: searchKeys.results(query ?? { q: '' }),
    queryFn: ({ pageParam, signal }) =>
      unwrap(
        api.GET('/api/v1/search', {
          params: { query: { ...query!, cursor: pageParam, limit: PAGE_SIZE } },
          signal,
        }),
      ),
    initialPageParam: undefined as string | undefined,
    getNextPageParam: (page) => page.next_cursor ?? undefined,
    enabled: Boolean(query?.q),
    placeholderData: keepPreviousData,
    staleTime: 30_000,
  })
}

/**
 * Where a suggestion lives, for lists that mix places: its project, and its
 * workspace too when it is not the one the person is in. Empty when the server
 * names neither.
 */
export function suggestionPlace(
  item: Pick<Suggestion, 'workspace_id' | 'workspace_name' | 'project_name'>,
  currentWorkspaceId?: string,
): string {
  const elsewhere = currentWorkspaceId !== undefined && item.workspace_id !== currentWorkspaceId
  return [elsewhere ? item.workspace_name : null, item.project_name].filter(Boolean).join(' / ')
}

export interface SuggestQuery {
  q: string
  workspaceId?: string
  /** Only this project, before the limit applies. */
  projectId?: string
  kinds?: MemoryKind[]
  limit?: number
}

/**
 * Titles that start with what is being typed, for the pickers and the palette.
 * Every typeahead goes through here, so its source can change in one place.
 */
export function suggest(
  { q, workspaceId, projectId, kinds, limit = 8 }: SuggestQuery,
  signal?: AbortSignal,
): Promise<Suggestion[]> {
  return unwrap(
    api.GET('/api/v1/search/suggest', {
      params: {
        query: {
          q,
          workspace_id: workspaceId ? [workspaceId] : undefined,
          project_id: projectId ? [projectId] : undefined,
          kind: kinds,
          limit,
        },
      },
      signal,
    }),
  ).then((result) => result.items)
}

/** Suggestions for what is typed, keeping the last ones on screen until the next arrive. */
export function useSuggestions(query: SuggestQuery) {
  return useQuery({
    queryKey: searchKeys.suggest(query),
    queryFn: ({ signal }) => suggest(query, signal),
    enabled: query.q.trim().length > 0,
    placeholderData: keepPreviousData,
    staleTime: 30_000,
  })
}

/** A value that follows the given one after it stopped changing for `delay` ms. */
export function useDebouncedValue<T>(value: T, delay: number): T {
  const [settled, setSettled] = useState(value)
  useEffect(() => {
    const timer = setTimeout(() => setSettled(value), delay)
    return () => clearTimeout(timer)
  }, [value, delay])
  return settled
}

/** How far the index of a workspace is. Admins only. */
export function useSearchStatus(workspaceId: string, poll: boolean) {
  return useQuery({
    queryKey: searchKeys.status(workspaceId),
    queryFn: () =>
      unwrap(
        api.GET('/api/v1/workspaces/{workspace_id}/search/status', {
          params: { path: { workspace_id: workspaceId } },
        }),
      ),
    refetchInterval: poll ? 60_000 : false,
  })
}

export function useReindex(workspaceId: string) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (embeddings: boolean) =>
      unwrap(
        api.POST('/api/v1/workspaces/{workspace_id}/search/reindex', {
          params: { path: { workspace_id: workspaceId } },
          body: { embeddings },
        }),
      ),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: searchKeys.all }),
  })
}
