import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api, unwrap } from '@/api/client'
import type { Schemas } from '@/api/client'

export type Person = Schemas['PersonWithAccess']
export type Candidate = Schemas['GrantCandidate']
export type GrantWrite = Schemas['PageGrantWrite']
export type SharedPage = Schemas['SharedPage']
export type Discussion = Schemas['GuestDiscussion']

export const grantKeys = {
  all: ['grants'] as const,
  mine: ['grants', 'mine'] as const,
  /** What one grant opens: the page, its views, its comments. */
  opened: (grantId: string) => ['grants', 'opened', grantId] as const,
  discussions: (grantId: string, pageId: string) =>
    ['grants', 'opened', grantId, 'discussions', pageId] as const,
  page: (pageId: string) => ['grants', 'page', pageId] as const,
  candidates: (pageId: string) => ['grants', 'page', pageId, 'candidates'] as const,
  workspace: (workspaceId: string) => ['grants', 'workspace', workspaceId] as const,
}

// --- Sharing ----------------------------------------------------------------

/** Everyone who can see the page, each with the reason. */
export function usePeopleWithAccess(pageId: string) {
  return useQuery({
    queryKey: grantKeys.page(pageId),
    queryFn: () =>
      unwrap(api.GET('/api/v1/pages/{page_id}/access', { params: { path: { page_id: pageId } } })),
    staleTime: 0,
  })
}

/** Who the page can be shared with, one by one. */
export function useCandidates(pageId: string, enabled: boolean) {
  return useQuery({
    queryKey: grantKeys.candidates(pageId),
    queryFn: () =>
      unwrap(
        api.GET('/api/v1/pages/{page_id}/grant-candidates', {
          params: { path: { page_id: pageId } },
        }),
      ),
    enabled,
    staleTime: 0,
  })
}

/** Shares the page with a person, changes what they were given or, with `null`, takes it back. */
export function useShareWith(pageId: string) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: ({ userId, grant }: { userId: string; grant: GrantWrite | null }) => {
      const params = { path: { page_id: pageId, user_id: userId } }
      return unwrap(
        grant
          ? api.PUT('/api/v1/pages/{page_id}/grants/{user_id}', { params, body: grant })
          : api.DELETE('/api/v1/pages/{page_id}/grants/{user_id}', { params }),
      )
    },
    onSuccess: (list) => {
      queryClient.setQueryData(grantKeys.page(pageId), list)
      void queryClient.invalidateQueries({ queryKey: grantKeys.all })
    },
  })
}

/** The people of the project who could read the page, for who a database is kept for. */
export function useProjectReaders(pageId: string, enabled: boolean) {
  return useQuery({
    queryKey: [...grantKeys.page(pageId), 'project'],
    queryFn: () =>
      unwrap(api.GET('/api/v1/pages/{page_id}/privacy', { params: { path: { page_id: pageId } } })),
    enabled,
    staleTime: 0,
  })
}

/** Keeps a database for some people of its project or, with `null`, opens it to all of them. */
export function useKeepFor(databaseId: string) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (people: string[] | null) =>
      unwrap(
        api.PATCH('/api/v1/databases/{database_id}', {
          params: { path: { database_id: databaseId } },
          body: { restricted_to: people },
        }),
      ),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: grantKeys.page(databaseId) }),
  })
}

/** What was shared with single people in the workspace, for its admins. */
export function useWorkspaceGrants(workspaceId: string, enabled = true) {
  return useQuery({
    enabled,
    queryKey: grantKeys.workspace(workspaceId),
    queryFn: () =>
      unwrap(
        api.GET('/api/v1/workspaces/{workspace_id}/page-grants', {
          params: { path: { workspace_id: workspaceId } },
        }),
      ),
    staleTime: 15_000,
  })
}

// --- Reading what was shared ------------------------------------------------

export function useSharedWithMe(enabled = true) {
  return useQuery({
    enabled,
    queryKey: grantKeys.mine,
    queryFn: () => unwrap(api.GET('/api/v1/shared-pages')),
    staleTime: 30_000,
    // Nothing tells of a new expiry or level: looked at again now and then.
    refetchInterval: 120_000,
  })
}

export const readShared = (grantId: string, pageId: string | undefined) =>
  unwrap(
    pageId
      ? api.GET('/api/v1/shared-pages/{grant_id}/pages/{page_id}', {
          params: { path: { grant_id: grantId, page_id: pageId } },
        })
      : api.GET('/api/v1/shared-pages/{grant_id}', { params: { path: { grant_id: grantId } } }),
  )

export const readSharedView = (grantId: string, pageId: string, viewId: string) =>
  unwrap(
    api.GET('/api/v1/shared-pages/{grant_id}/pages/{page_id}/views/{view_id}', {
      params: { path: { grant_id: grantId, page_id: pageId, view_id: viewId } },
    }),
  )

export function useDiscussions(grantId: string, pageId: string) {
  return useQuery({
    queryKey: grantKeys.discussions(grantId, pageId),
    queryFn: () =>
      unwrap(
        api.GET('/api/v1/shared-pages/{grant_id}/pages/{page_id}/discussions', {
          params: { path: { grant_id: grantId, page_id: pageId } },
        }),
      ),
    refetchInterval: 60_000,
  })
}

/** Opens a discussion on the page or, with `threadId`, answers in one. */
export function useComment(grantId: string, pageId: string) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: ({ text, threadId }: { text: string; threadId?: string }) => {
      const path = { grant_id: grantId, page_id: pageId }
      return unwrap(
        threadId
          ? api.POST(
              '/api/v1/shared-pages/{grant_id}/pages/{page_id}/discussions/{thread_id}/replies',
              { params: { path: { ...path, thread_id: threadId } }, body: { text } },
            )
          : api.POST('/api/v1/shared-pages/{grant_id}/pages/{page_id}/discussions', {
              params: { path },
              body: { text },
            }),
      )
    },
    onSuccess: (list) => queryClient.setQueryData(grantKeys.discussions(grantId, pageId), list),
  })
}
