import { keepPreviousData, useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect } from 'react'
import { api, isApiError, unwrap } from '@/api/client'
import type { ApiError, Schemas } from '@/api/client'
import type { QueryClient } from '@tanstack/react-query'

export type SiteSettings = Schemas['SiteSettings']
export type SitePreview = Schemas['SitePreview']
export type SiteState = Schemas['SiteState']
export type SiteRead = Schemas['SiteRead']
export type SiteNode = Schemas['SiteNode']
export type SiteItem = Schemas['SiteItem']
export type SiteView = Schemas['SiteView']
export type SiteBoardElement = Schemas['SiteBoardElement']

const siteKey = (project: string | undefined) => ['project-site', project] as const
const projectParams = (project_id: string) => ({ path: { project_id } })
const anonymous = { credentials: 'omit' as const, cache: 'no-store' as const }
const REFRESH_INTERVAL = 5 * 60_000
const publicSiteKey = (slug: string) => ['public-site', slug] as const
const retryAt = new WeakMap<ApiError, number>()

const publicReadOptions = {
  retry: (_failures: number, error: unknown) => isApiError(error, 429),
  retryDelay: (_failures: number, error: unknown) => {
    if (!isApiError(error, 429)) return 0
    const delay = (error.retryAfter ?? 15) * 1000
    retryAt.set(error, Date.now() + delay)
    return delay
  },
  gcTime: 0,
  staleTime: Infinity,
  refetchOnWindowFocus: false,
  refetchOnReconnect: false,
}

export function sitePath(slug: string, item?: string) {
  return item ? `/s/${slug}/${item}` : `/s/${slug}`
}

/** A page move can take the site of a project offline: what was read of it is stale. */
export function invalidateProjectSites(queryClient: QueryClient) {
  void queryClient.invalidateQueries({ queryKey: ['project-site'] })
}

export function useProjectSite(project: string | undefined) {
  return useQuery({
    queryKey: siteKey(project),
    queryFn: () =>
      unwrap(api.GET('/api/v1/projects/{project_id}/site', { params: projectParams(project!) })),
    enabled: !!project,
    retry: false,
    staleTime: 15_000,
  })
}

export function useSitePreview(project: string, settings: SiteSettings, enabled: boolean) {
  return useQuery({
    queryKey: ['site-preview', project, settings],
    queryFn: ({ signal }) =>
      unwrap(
        api.POST('/api/v1/projects/{project_id}/site/preview', {
          params: projectParams(project),
          body: settings,
          signal,
        }),
      ),
    enabled,
    retry: false,
  })
}

export function usePublishSite(project: string) {
  const client = useQueryClient()
  return useMutation({
    mutationFn: (body: Schemas['SiteConfirmation']) =>
      unwrap(
        api.PUT('/api/v1/projects/{project_id}/site', { params: projectParams(project), body }),
      ),
    onSuccess: async (state) => {
      client.setQueryData(siteKey(project), state)
      await client.invalidateQueries({ queryKey: ['site-preview', project] })
    },
  })
}

export function useUnpublishSite(project: string) {
  const client = useQueryClient()
  return useMutation({
    mutationFn: () =>
      unwrap(api.DELETE('/api/v1/projects/{project_id}/site', { params: projectParams(project) })),
    onSuccess: async (state) => {
      client.setQueryData(siteKey(project), state)
      await client.invalidateQueries({ queryKey: ['site-preview', project] })
    },
  })
}

export function publicSiteQuery(slug: string, item?: string) {
  return {
    queryKey: [...publicSiteKey(slug), 'page', item],
    queryFn: ({ signal }: { signal: AbortSignal }) =>
      unwrap(
        api.GET('/api/v1/public/sites/{slug}', {
          ...anonymous,
          signal,
          params: { path: { slug }, query: { item } },
        }),
      ),
    ...publicReadOptions,
  }
}

export function usePublicSite(slug: string, item?: string) {
  return useQuery({ ...publicSiteQuery(slug, item), placeholderData: keepPreviousData })
}

export function usePublicSiteRefresh(slug: string) {
  const client = useQueryClient()
  useEffect(() => {
    const refresh = async () => {
      if (document.visibilityState === 'hidden') return
      const filters = {
        queryKey: publicSiteKey(slug),
        type: 'active' as const,
        // Let a throttled query finish its scheduled Retry-After delay.
        predicate: ({ state }: { state: { fetchFailureReason: unknown } }) => {
          const error = state.fetchFailureReason
          return !isApiError(error, 429) || Date.now() >= (retryAt.get(error) ?? 0)
        },
      }
      // Refetch alone can reuse the initial request when there is no cached data.
      await client.cancelQueries(filters)
      await client.refetchQueries(filters, { cancelRefetch: true })
    }
    window.addEventListener('focus', refresh)
    document.addEventListener('visibilitychange', refresh)
    const timer = window.setInterval(refresh, REFRESH_INTERVAL)
    return () => {
      window.removeEventListener('focus', refresh)
      document.removeEventListener('visibilitychange', refresh)
      window.clearInterval(timer)
    }
  }, [client, slug])
}

export function usePublicSiteItem(slug: string, item_id: string) {
  return useQuery({
    queryKey: [...publicSiteKey(slug), 'item', item_id],
    queryFn: ({ signal }) =>
      unwrap(
        api.GET('/api/v1/public/sites/{slug}/items/{item_id}', {
          ...anonymous,
          signal,
          params: { path: { slug, item_id } },
        }),
      ),
    ...publicReadOptions,
  })
}

export function useSiteSearch(slug: string, q: string) {
  return useQuery({
    queryKey: [...publicSiteKey(slug), 'search', q],
    queryFn: ({ signal }) =>
      unwrap(
        api.GET('/api/v1/public/sites/{slug}/search', {
          ...anonymous,
          signal,
          params: { path: { slug }, query: { q } },
        }),
      ),
    enabled: !!q,
    ...publicReadOptions,
  })
}

export function recordVisit(slug: string) {
  void api
    .POST('/api/v1/public/sites/{slug}/visits', {
      ...anonymous,
      params: { path: { slug } },
    })
    .catch(() => {})
}
