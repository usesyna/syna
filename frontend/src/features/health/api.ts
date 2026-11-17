import { useInfiniteQuery, useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api, unwrap } from '@/api/client'
import type { Schemas } from '@/api/client'
import { settingsKeys } from '@/features/settings/api'

export type StalePage = Schemas['StalePageOut']
export type StalePages = Schemas['StalePagesOut']
export type PageReview = Schemas['PageReviewOut']

export const PAGE_SIZE = 50

export const healthKeys = {
  stale: (workspaceId: string, projectId: string) =>
    ['health', 'stale', workspaceId, projectId || 'all'] as const,
  review: (pageId: string) => ['health', 'review', pageId] as const,
}

/**
 * The pages nobody has touched for longer than the workspace's threshold, a page at a time:
 * the whole workspace, or one project.
 */
export function useStalePages(workspaceId: string, projectId: string, enabled = true) {
  return useInfiniteQuery({
    queryKey: healthKeys.stale(workspaceId, projectId),
    initialPageParam: 0,
    queryFn: ({ pageParam }) =>
      projectId
        ? unwrap(
            api.GET('/api/v1/projects/{project_id}/health/stale-pages', {
              params: {
                path: { project_id: projectId },
                query: { limit: PAGE_SIZE, offset: pageParam },
              },
            }),
          )
        : unwrap(
            api.GET('/api/v1/workspaces/{workspace_id}/health/stale-pages', {
              params: {
                path: { workspace_id: workspaceId },
                query: { limit: PAGE_SIZE, offset: pageParam },
              },
            }),
          ),
    getNextPageParam: (last, pages) => {
      const loaded = pages.reduce((sum, page) => sum + page.items.length, 0)
      return loaded < last.total ? loaded : undefined
    },
    enabled,
  })
}

/** When a page was last confirmed as still accurate, and by whom. */
export function usePageReview(pageId: string, enabled = true) {
  return useQuery({
    queryKey: healthKeys.review(pageId),
    queryFn: () =>
      unwrap(api.GET('/api/v1/pages/{page_id}/review', { params: { path: { page_id: pageId } } })),
    enabled,
  })
}

/** Marks a page as still accurate. It leaves the stale lists until the threshold passes again. */
export function useMarkReviewed() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (pageId: string) =>
      unwrap(api.POST('/api/v1/pages/{page_id}/review', { params: { path: { page_id: pageId } } })),
    onSuccess: (review) => {
      queryClient.setQueryData(healthKeys.review(review.page_id), review)
      void queryClient.invalidateQueries({ queryKey: ['health', 'stale'] })
    },
  })
}

/** Sets after how many days without an edit or a review a page is listed as stale. */
export function useSetStaleDays(workspaceId: string) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (days: number) =>
      unwrap(
        api.PATCH('/api/v1/workspaces/{workspace_id}/settings', {
          params: { path: { workspace_id: workspaceId } },
          body: { stale_page_days: days },
        }),
      ),
    onSuccess: (settings) => {
      queryClient.setQueryData(settingsKeys.settings(workspaceId), settings)
      void queryClient.invalidateQueries({ queryKey: ['health', 'stale'] })
    },
  })
}
