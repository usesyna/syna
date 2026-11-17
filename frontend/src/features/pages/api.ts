import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import type { QueryClient } from '@tanstack/react-query'
import { api, unwrap } from '@/api/client'
import type { Schemas } from '@/api/client'

export type PageNode = Schemas['PageNode']
export type PageOut = Schemas['PageOut']
export type PageKind = Schemas['PageKind']
export type TrashedPage = Schemas['TrashedPage']
export type PageLevelChange = Schemas['PageLevelChange']
export type PageRevision = Schemas['PageRevisionOut']
export type PageRevisionDetail = Schemas['PageRevisionDetail']

/** Query keys of the pages domain. Everything starts with 'pages' or the project. */
export const pageKeys = {
  all: ['pages'] as const,
  /** Children of a page, or the root pages of a project when `parentId` is null. */
  children: (projectId: string, parentId: string | null) =>
    ['pages', 'children', projectId, parentId ?? 'root'] as const,
  page: (pageId: string) => ['pages', 'page', pageId] as const,
  revisions: (pageId: string) => ['pages', 'revisions', pageId] as const,
  revision: (pageId: string, revisionId: string) =>
    ['pages', 'revisions', pageId, revisionId] as const,
  trash: (projectId: string) => ['pages', 'trash', projectId] as const,
}

export async function fetchChildren(
  projectId: string,
  parentId: string | null,
): Promise<PageNode[]> {
  if (parentId === null) {
    return unwrap(
      api.GET('/api/v1/projects/{project_id}/pages', {
        params: { path: { project_id: projectId } },
      }),
    )
  }
  return unwrap(
    api.GET('/api/v1/pages/{page_id}/children', { params: { path: { page_id: parentId } } }),
  )
}

/** Root pages of a project (`parentId` null) or the children of a page, loaded on demand. */
export function usePageChildren(projectId: string, parentId: string | null, enabled = true) {
  return useQuery({
    queryKey: pageKeys.children(projectId, parentId),
    queryFn: () => fetchChildren(projectId, parentId),
    enabled,
    staleTime: 30_000,
  })
}

export function usePage(pageId: string | undefined, options: { refetchInterval?: number } = {}) {
  return useQuery({
    queryKey: pageKeys.page(pageId ?? ''),
    queryFn: () =>
      unwrap(api.GET('/api/v1/pages/{page_id}', { params: { path: { page_id: pageId! } } })),
    enabled: Boolean(pageId),
    refetchInterval: options.refetchInterval,
  })
}

/** Refreshes everything that shows the tree: siblings, children, breadcrumbs and the trash. */
export function invalidatePages(queryClient: QueryClient): Promise<void> {
  return queryClient.invalidateQueries({ queryKey: pageKeys.all })
}

export function useCreatePage(projectId: string) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (body: Schemas['PageCreate']) =>
      unwrap(
        api.POST('/api/v1/projects/{project_id}/pages', {
          params: { path: { project_id: projectId } },
          body,
        }),
      ),
    onSuccess: (page) => {
      queryClient.setQueryData(pageKeys.page(page.id), page)
      void invalidatePages(queryClient)
    },
  })
}

export function useUpdatePage() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: ({ pageId, ...body }: Schemas['PageUpdate'] & { pageId: string }) =>
      unwrap(api.PATCH('/api/v1/pages/{page_id}', { params: { path: { page_id: pageId } }, body })),
    onSuccess: (page) => {
      queryClient.setQueryData(pageKeys.page(page.id), page)
      void invalidatePages(queryClient)
    },
  })
}

export interface MoveTarget {
  /** Another project of the same workspace; omitted to stay. */
  projectId?: string
  /** Null moves the page to the top level. */
  parentId: string | null
  /** The sibling to place the page before; null places it last. */
  beforeId: string | null
}

export function useMovePage() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: ({ pageId, target }: { pageId: string; target: MoveTarget }) =>
      unwrap(
        api.POST('/api/v1/pages/{page_id}/move', {
          params: { path: { page_id: pageId } },
          body: {
            project_id: target.projectId ?? null,
            parent_id: target.parentId,
            before_id: target.beforeId,
          },
        }),
      ),
    onSettled: () => invalidatePages(queryClient),
  })
}

export function useChangeLevel(pageId: string) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (body: Schemas['PageLevelUpdate']) =>
      unwrap(
        api.PUT('/api/v1/pages/{page_id}/level', { params: { path: { page_id: pageId } }, body }),
      ),
    onSuccess: (outcome) => {
      if (!outcome.applied) return
      queryClient.setQueryData(pageKeys.page(pageId), outcome.page)
      void invalidatePages(queryClient)
    },
  })
}

/** Who would gain or lose access with a level, without changing anything. */
export function useLevelPreview(pageId: string, levelRank: number | null) {
  return useQuery({
    queryKey: ['pages', 'level-preview', pageId, levelRank] as const,
    queryFn: () =>
      unwrap(
        api.PUT('/api/v1/pages/{page_id}/level', {
          params: { path: { page_id: pageId } },
          body: { level_rank: levelRank!, dry_run: true, confirm_lowering: false },
        }),
      ),
    enabled: levelRank !== null,
    staleTime: 0,
    gcTime: 0,
  })
}

export function useTrashPage() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (pageId: string) =>
      unwrap(api.DELETE('/api/v1/pages/{page_id}', { params: { path: { page_id: pageId } } })),
    onSettled: () => invalidatePages(queryClient),
  })
}

export function useRestorePage() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (pageId: string) =>
      unwrap(
        api.POST('/api/v1/pages/{page_id}/restore', { params: { path: { page_id: pageId } } }),
      ),
    onSettled: () => invalidatePages(queryClient),
  })
}

export function usePurgePage() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (pageId: string) =>
      unwrap(api.POST('/api/v1/pages/{page_id}/purge', { params: { path: { page_id: pageId } } })),
    onSettled: () => invalidatePages(queryClient),
  })
}

export function useTrash(projectId: string | undefined) {
  return useQuery({
    queryKey: pageKeys.trash(projectId ?? ''),
    queryFn: () =>
      unwrap(
        api.GET('/api/v1/projects/{project_id}/trash', {
          params: { path: { project_id: projectId! } },
        }),
      ),
    enabled: Boolean(projectId),
  })
}

export function useRevisions(pageId: string, enabled = true) {
  return useQuery({
    queryKey: pageKeys.revisions(pageId),
    queryFn: () =>
      unwrap(
        api.GET('/api/v1/pages/{page_id}/revisions', { params: { path: { page_id: pageId } } }),
      ),
    enabled,
  })
}

export function useRevision(pageId: string, revisionId: string | null) {
  return useQuery({
    queryKey: pageKeys.revision(pageId, revisionId ?? ''),
    queryFn: () =>
      unwrap(
        api.GET('/api/v1/pages/{page_id}/revisions/{revision_id}', {
          params: { path: { page_id: pageId, revision_id: revisionId! } },
        }),
      ),
    enabled: revisionId !== null,
    staleTime: Infinity,
  })
}

export function useSaveVersion(pageId: string) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (label: string | null) =>
      unwrap(
        api.POST('/api/v1/pages/{page_id}/revisions', {
          params: { path: { page_id: pageId } },
          body: { label },
        }),
      ),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: pageKeys.revisions(pageId) }),
  })
}

export function useRestoreRevision(pageId: string) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (revisionId: string) =>
      unwrap(
        api.POST('/api/v1/pages/{page_id}/revisions/{revision_id}/restore', {
          params: { path: { page_id: pageId, revision_id: revisionId } },
        }),
      ),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: pageKeys.revisions(pageId) }),
  })
}
