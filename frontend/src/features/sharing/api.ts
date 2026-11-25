import { keepPreviousData, useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import type { QueryClient } from '@tanstack/react-query'
import { api, isApiError, unwrap } from '@/api/client'
import type { Schemas } from '@/api/client'
import { settingsKeys } from '@/features/settings/api'

export type PublicLinkState = Schemas['PublicLinkState']
export type PublicLinkInfo = Schemas['PublicLinkInfo']
export type PublicLinkPreview = Schemas['PublicLinkPreview']
export type WorkspacePublicLink = Schemas['WorkspacePublicLink']
export type PublicLinksMode = Schemas['WorkspaceSettings']['public_links']

export const sharingKeys = {
  all: ['sharing'] as const,
  page: (pageId: string) => ['sharing', 'page', pageId] as const,
  preview: (pageId: string, includeSubpages: boolean, resume: boolean) =>
    ['sharing', 'preview', pageId, includeSubpages, resume] as const,
  workspace: (workspaceId: string) => ['sharing', 'workspace', workspaceId] as const,
}

/** Whether the page is public, and its link for who may manage it. */
export function usePublicLink(pageId: string) {
  return useQuery({
    queryKey: sharingKeys.page(pageId),
    queryFn: () =>
      unwrap(
        api.GET('/api/v1/pages/{page_id}/public-link', { params: { path: { page_id: pageId } } }),
      ),
    staleTime: 15_000,
  })
}

/** Exactly what a link would make public now. Refused (403) when the caller may not publish. */
export function usePublicLinkPreview(
  pageId: string,
  {
    includeSubpages,
    resume = false,
    enabled = true,
  }: {
    includeSubpages: boolean
    resume?: boolean
    enabled?: boolean
  },
) {
  return useQuery({
    queryKey: sharingKeys.preview(pageId, includeSubpages, resume),
    queryFn: () =>
      unwrap(
        api.POST('/api/v1/pages/{page_id}/public-link/preview', {
          params: { path: { page_id: pageId } },
          body: { include_subpages: includeSubpages, resume },
        }),
      ),
    enabled,
    placeholderData: keepPreviousData,
    staleTime: 0,
    retry: false,
  })
}

/** What a confirmation sends back, exactly as the preview that the person saw returned it. */
export function previewScope(preview: PublicLinkPreview) {
  return {
    page_ids: preview.page_ids,
    attachment_ids: preview.attachment_ids,
    level_rank: preview.level_rank,
    project_id: preview.project_id,
    // The preview says that the values of its databases become public (see Exposure).
    database_values: preview.databases > 0,
  }
}

/** The fresh preview of a 409 `public_link.preview_stale`: what the link would show now. */
export function stalePreview(error: unknown): PublicLinkPreview | null {
  if (!isApiError(error, 409) || error.code !== 'public_link.preview_stale') return null
  const preview = error.params.preview
  return preview && typeof preview === 'object' ? (preview as PublicLinkPreview) : null
}

/** True when the confirmation went without the preview it must repeat (422). */
export function scopeMissing(error: unknown): boolean {
  return isApiError(error, 422) && error.code === 'public_link.scope_required'
}

/** Puts the fresh preview of a stale confirmation in place of the one the person saw. */
function showFresh(queryClient: QueryClient, pageId: string, error: unknown) {
  const fresh = stalePreview(error)
  if (!fresh) return
  queryClient.setQueriesData<PublicLinkPreview>(
    { queryKey: ['sharing', 'preview', pageId] },
    (old) => (old && old.include_subpages === fresh.include_subpages ? fresh : old),
  )
}

export function useCreatePublicLink(pageId: string) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (options: {
      include_subpages: boolean
      expires_at: string | null
      page_ids: string[]
      attachment_ids: string[]
      level_rank: number
      project_id: string
    }) =>
      unwrap(
        api.POST('/api/v1/pages/{page_id}/public-link', {
          params: { path: { page_id: pageId } },
          body: { ...options, confirm: true },
        }),
      ),
    onSuccess: (state) => queryClient.setQueryData(sharingKeys.page(pageId), state),
    onError: (error) => showFresh(queryClient, pageId, error),
    onSettled: (_data, error) => {
      // A stale answer already carries the fresh preview: asking again would only race it.
      if (stalePreview(error))
        return queryClient.invalidateQueries({ queryKey: sharingKeys.page(pageId) })
      return queryClient.invalidateQueries({ queryKey: sharingKeys.all })
    },
  })
}

export interface LinkChange {
  include_subpages?: boolean
  expires_at?: string | null
  /** Confirms the link again as previewed: serves a paused one, publishes what waits. */
  resume?: boolean
  /** Exactly the pages and files of the preview that was confirmed. */
  page_ids?: string[]
  attachment_ids?: string[]
  level_rank?: number
  project_id?: string
}

export function useUpdatePublicLink(pageId: string) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (change: LinkChange) =>
      unwrap(
        api.PATCH('/api/v1/pages/{page_id}/public-link', {
          params: { path: { page_id: pageId } },
          // The person saw the preview of what the change shows before saving it.
          body: { ...change, confirm: true },
        }),
      ),
    onSuccess: (state) => queryClient.setQueryData(sharingKeys.page(pageId), state),
    onError: (error) => showFresh(queryClient, pageId, error),
    onSettled: (_data, error) => {
      if (stalePreview(error))
        return queryClient.invalidateQueries({ queryKey: sharingKeys.page(pageId) })
      return queryClient.invalidateQueries({ queryKey: sharingKeys.all })
    },
  })
}

export function useRevokePublicLink(pageId: string) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: () =>
      unwrap(
        api.DELETE('/api/v1/pages/{page_id}/public-link', {
          params: { path: { page_id: pageId } },
        }),
      ),
    onSettled: () => queryClient.invalidateQueries({ queryKey: sharingKeys.all }),
  })
}

/** Every link of the workspace that is not revoked. Owners and admins only. */
export function useWorkspacePublicLinks(workspaceId: string) {
  return useQuery({
    queryKey: sharingKeys.workspace(workspaceId),
    queryFn: () =>
      unwrap(
        api.GET('/api/v1/workspaces/{workspace_id}/public-links', {
          params: { path: { workspace_id: workspaceId } },
        }),
      ),
  })
}

export function useRevokeWorkspacePublicLink(workspaceId: string) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (linkId: string) =>
      unwrap(
        api.DELETE('/api/v1/workspaces/{workspace_id}/public-links/{link_id}', {
          params: { path: { workspace_id: workspaceId, link_id: linkId } },
        }),
      ),
    onSettled: () => queryClient.invalidateQueries({ queryKey: sharingKeys.all }),
  })
}

export function useUpdateSharingSettings(workspaceId: string) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (change: {
      public_links?: PublicLinksMode
      public_links_show_workspace?: boolean
    }) =>
      unwrap(
        api.PATCH('/api/v1/workspaces/{workspace_id}/settings', {
          params: { path: { workspace_id: workspaceId } },
          body: change,
        }),
      ),
    onSuccess: (settings) => queryClient.setQueryData(settingsKeys.settings(workspaceId), settings),
    onSettled: () => queryClient.invalidateQueries({ queryKey: sharingKeys.all }),
  })
}
