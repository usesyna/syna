import { queryOptions, useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { sidebarUndoKey, useSidebarUndo } from '@/features/sidebar/undo'
import type { ReplayAction } from '@/features/databases/undoOffer'
import {
  guardHistoryAccount,
  guardHistoryResponse,
  rememberUndoReplay,
  undoReplayHeaders,
} from '@/lib/historyOwner'

import type { QueryClient } from '@tanstack/react-query'
import { api, isApiError, unwrap } from '@/api/client'
import type { Schemas } from '@/api/client'
import { useInvalidateRules } from '@/features/automations/api'
import { invalidateFiles } from '@/features/files/library/api'
import { invalidateProjectSites } from '@/features/sites/api'
import {
  beginRowMetadataEdit,
  databaseKeys,
  invalidateSubpageValues,
} from '@/features/databases/api'
import type { RowDetail } from '@/features/databases/model/types'
import type { UseQueryOptions } from '@tanstack/react-query'
import { projectActivityEdited } from '@/features/projects/activityEvents'

export type PageNode = Schemas['PageNode']
export type WhiteboardNode = Schemas['WhiteboardNode']
/** What the tree holds under a page: sub-pages and whiteboards (leaves). */
export type TreeNode = PageNode | WhiteboardNode

export const isPageNode = (node: TreeNode): node is PageNode => node.node === 'page'
export type PageOut = Schemas['PageOut']
export type PageCover = Schemas['PageCover']
export type PageDuplicated = Schemas['PageDuplicated']
export type CoverToken = NonNullable<PageCover['token']>
export type PageKind = Schemas['PageKind']
export type TrashedPage = Schemas['TrashedPage']
export type PageLevelChange = Schemas['PageLevelChange']
export type PageRevision = Schemas['PageRevisionOut']
export type PageRevisionDetail = Schemas['PageRevisionDetail']
export type PageRevisionComparison = Schemas['PageRevisionComparison']
export type RevisionBlockChange = Schemas['RevisionBlockChange']
export type RevisionBlockPreview = Schemas['RevisionBlockPreview']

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

export const ROW_PAGE_REFRESH_MS = 60_000

export async function fetchChildren(
  projectId: string,
  parentId: string | null,
): Promise<TreeNode[]> {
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
export function usePageChildren(
  projectId: string,
  parentId: string | null,
  enabled = true,
  /** Asks again this often (ms) while the list is shown. */
  refetchInterval?: number,
) {
  const client = useQueryClient()
  return useQuery({
    queryKey: pageKeys.children(projectId, parentId),
    queryFn: async () =>
      (await fetchChildren(projectId, parentId)).map((node) =>
        isPageNode(node) ? applyPageEdits(client, node) : node,
      ),
    enabled,
    staleTime: 30_000,
    refetchInterval,
    refetchIntervalInBackground: false,
  })
}

export function pageQueryOptions(pageId: string, { prefetch = false } = {}) {
  return queryOptions({
    queryKey: pageKeys.page(pageId),
    queryFn: async (context) =>
      applyPageEdits(
        context.client,
        await unwrap(
          api.GET('/api/v1/pages/{page_id}', {
            params: { path: { page_id: pageId } },
            signal: prefetch ? undefined : context.signal,
          }),
        ),
      ),
    staleTime: 10_000,
  })
}

export function usePage(
  pageId: string | undefined,
  options: Pick<
    UseQueryOptions<PageOut, Error, PageOut, ReturnType<typeof pageKeys.page>>,
    'refetchInterval'
  > = {},
) {
  return useQuery({
    ...pageQueryOptions(pageId ?? ''),
    enabled: Boolean(pageId),
    refetchInterval: options.refetchInterval,
    refetchIntervalInBackground: false,
  })
}

/** Refreshes everything that shows the tree: siblings, children, breadcrumbs and the trash. */
export function invalidatePages(queryClient: QueryClient): Promise<void> {
  return queryClient.invalidateQueries({ queryKey: pageKeys.all })
}

// --- Optimistic changes to the tree ----------------------------------------
//
// The tree answers at once; the server's answer replaces the guess when it
// arrives, and an error puts the server's state back.

type ChildLists = [readonly unknown[], TreeNode[] | undefined][]

function childLists(queryClient: QueryClient): ChildLists {
  return queryClient.getQueriesData<TreeNode[]>({ queryKey: ['pages', 'children'] })
}

function findNode(queryClient: QueryClient, nodeId: string): TreeNode | undefined {
  for (const [, list] of childLists(queryClient)) {
    const found = list?.find((node) => node.id === nodeId)
    if (found) return found
  }
  return undefined
}

function updateLists(
  queryClient: QueryClient,
  change: (list: TreeNode[], key: readonly unknown[]) => TreeNode[],
): void {
  for (const [key, list] of childLists(queryClient)) {
    if (list) queryClient.setQueryData(key, change(list, key))
  }
}

/** Takes a node out of the cached lists at once; the result puts those lists back. */
export function removeTreeNode(queryClient: QueryClient, nodeId: string): () => void {
  const before = childLists(queryClient).filter(([, list]) =>
    list?.some((node) => node.id === nodeId),
  )
  updateLists(queryClient, (list) => list.filter((node) => node.id !== nodeId))
  return () => {
    for (const [key, list] of before) queryClient.setQueryData(key, list)
  }
}

/** Renames and icon changes show in the tree and the page before the server confirms. */
function patchNode(queryClient: QueryClient, pageId: string, patch: PageMetadata): void {
  updateLists(queryClient, (list) =>
    list.map((node) => (node.id === pageId && isPageNode(node) ? { ...node, ...patch } : node)),
  )
  queryClient.setQueryData<PageOut>(pageKeys.page(pageId), (page) =>
    page ? { ...page, ...patch } : page,
  )
}

type PageMetadata = Partial<Pick<PageOut, 'title' | 'icon'>>
type PageEdits = {
  base: PageMetadata
  patches: Set<PageMetadata>
  tail: Promise<unknown>
  isCurrent: () => boolean
}

const pageEdits = new WeakMap<QueryClient, Map<string, PageEdits>>()

function applyPageEdits<T extends Pick<PageOut, 'id' | 'title' | 'icon'>>(
  client: QueryClient,
  page: T,
): T {
  const edits = pageEdits.get(client)?.get(page.id)
  if (!edits?.isCurrent()) return page
  return { ...page, ...Object.assign({}, ...edits.patches) }
}

/** Moves a page or a nested whiteboard between the cached lists, as the server will. */
export function moveTreeNode(queryClient: QueryClient, nodeId: string, target: MoveTarget): void {
  const node = findNode(queryClient, nodeId)
  if (!node) return
  const projectId = target.projectId ?? node.project_id
  const moved = { ...node, project_id: projectId, parent_id: target.parentId } as TreeNode
  updateLists(queryClient, (list, key) => {
    const without = list.filter((item) => item.id !== nodeId)
    // Whiteboards at the top level of a project are listed on their own, not with the pages.
    const isTarget =
      key[2] === projectId &&
      key[3] === (target.parentId ?? 'root') &&
      (isPageNode(node) || target.parentId !== null)
    if (!isTarget) {
      // The new parent shows its chevron even if its children are not loaded.
      return without.map((item) =>
        item.id === target.parentId && isPageNode(item) ? { ...item, has_children: true } : item,
      )
    }
    const index = target.beforeId ? without.findIndex((item) => item.id === target.beforeId) : -1
    return index === -1
      ? [...without, moved]
      : [...without.slice(0, index), moved, ...without.slice(index)]
  })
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
      projectActivityEdited(page.project_id)
      void invalidatePages(queryClient)
      if (page.parent_id) void invalidateSubpageValues(queryClient)
    },
  })
}

export function useUpdatePage() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: ({ pageId, ...body }: Schemas['PageUpdate'] & { pageId: string }) => {
      const send = () =>
        unwrap(
          api.PATCH('/api/v1/pages/{page_id}', { params: { path: { page_id: pageId } }, body }),
        )
      const edits = pageEdits.get(queryClient)?.get(pageId)
      if (!edits || (body.title == null && body.icon === undefined)) return send()
      const request = edits.tail.then(() => {
        if (!edits.isCurrent()) throw new DOMException('The account changed', 'AbortError')
        return send()
      })
      edits.tail = request.catch(() => undefined)
      return request
    },
    onMutate: ({ pageId, title, icon }) => {
      const isCurrent = guardHistoryAccount(queryClient)
      if (title == null && icon === undefined) return { isCurrent }
      void queryClient.cancelQueries({ queryKey: pageKeys.page(pageId), exact: true })
      void queryClient.cancelQueries({ queryKey: ['pages', 'children'] })
      let all = pageEdits.get(queryClient)
      if (!all) {
        all = new Map()
        pageEdits.set(queryClient, all)
      }
      let edits = all.get(pageId)
      if (!edits?.isCurrent()) {
        const page =
          queryClient.getQueryData<PageOut>(pageKeys.page(pageId)) ??
          findNode(queryClient, pageId) ??
          queryClient.getQueryData<RowDetail>(databaseKeys.row(pageId))
        edits = {
          base: page ? { title: page.title, icon: page.icon } : {},
          patches: new Set(),
          tail: Promise.resolve(),
          isCurrent,
        }
        all.set(pageId, edits)
      }
      const patch = {
        ...(title != null ? { title } : {}),
        ...(icon !== undefined ? { icon } : {}),
      }
      const page =
        queryClient.getQueryData<PageOut>(pageKeys.page(pageId)) ?? findNode(queryClient, pageId)
      const databaseId = page && 'kind' in page && page.kind === 'row' ? page.parent_id : null
      const settleRow = beginRowMetadataEdit(queryClient, pageId, databaseId, patch)
      edits.patches.add(patch)
      patchNode(queryClient, pageId, patch)
      return {
        isCurrent,
        settle(page?: PageOut) {
          settleRow?.(
            page && {
              ...(patch.title !== undefined ? { title: page.title } : {}),
              ...(patch.icon !== undefined ? { icon: page.icon } : {}),
            },
          )
          if (page) edits.base = { title: page.title, icon: page.icon }
          edits.patches.delete(patch)
          if (!edits.patches.size && all.get(pageId) === edits) all.delete(pageId)
          if (isCurrent()) {
            patchNode(
              queryClient,
              pageId,
              Object.assign(
                {
                  ...(patch.title !== undefined && edits.base.title !== undefined
                    ? { title: edits.base.title }
                    : {}),
                  ...(patch.icon !== undefined && edits.base.icon !== undefined
                    ? { icon: edits.base.icon }
                    : {}),
                },
                ...edits.patches,
              ),
            )
          }
        },
      }
    },
    onSuccess: async (page, { title, icon }, context) => {
      context?.settle?.(page)
      if (!context?.isCurrent()) return
      // A navigation or prefetch may have started a read while the write was in flight.
      await queryClient.cancelQueries({ queryKey: pageKeys.page(page.id), exact: true })
      if (!context.isCurrent()) return
      queryClient.setQueryData(pageKeys.page(page.id), applyPageEdits(queryClient, page))
      projectActivityEdited(page.project_id)
      if (page.kind === 'row' && title != null) {
        void queryClient.invalidateQueries({ queryKey: ['tasks'] })
        void queryClient.invalidateQueries({ queryKey: ['home'] })
      }
      if (page.parent_id && (title != null || icon !== undefined)) {
        void invalidateSubpageValues(queryClient)
      }
    },
    onError: (_error, _vars, context) => context?.settle?.(),
    onSettled: (_page, _error, { pageId }, context) => {
      if (context?.isCurrent() && !pageEdits.get(queryClient)?.get(pageId))
        return invalidatePages(queryClient)
    },
  })
}

/** Uploads an image as the cover of a doc page; the answer is the page with its new cover. */
export function useUploadCover(pageId: string) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (file: File) =>
      unwrap(
        api.POST('/api/v1/pages/{page_id}/cover', {
          params: { path: { page_id: pageId } },
          body: { file: '' },
          bodySerializer: () => {
            const form = new FormData()
            form.set('file', file)
            return form
          },
        }),
      ),
    onSuccess: (page) => {
      queryClient.setQueryData(pageKeys.page(pageId), page)
      projectActivityEdited(page.project_id)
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

function moveBody(target: MoveTarget) {
  return {
    project_id: target.projectId ?? null,
    parent_id: target.parentId,
    before_id: target.beforeId,
  }
}

/** What moving the page would change, without moving it: who gains access across projects. */
export function previewMove(pageId: string, target: MoveTarget) {
  return unwrap(
    api.POST('/api/v1/pages/{page_id}/move', {
      params: { path: { page_id: pageId } },
      body: { ...moveBody(target), dry_run: true },
    }),
  )
}

/** The dry run of a move to another project, shown before the person confirms it. */
export function useMovePreview(
  pageId: string,
  target: MoveTarget | null,
  /** The same preview for a whiteboard, nested or not. */
  previewOf: (
    id: string,
    target: MoveTarget,
  ) => Promise<{
    move_change?: Schemas['ContentMoveChange'] | null
    site_offline?: string | null
  }> = previewMove,
) {
  return useQuery({
    queryKey: ['pages', 'move-preview', pageId, target] as const,
    queryFn: () => previewOf(pageId, target!),
    enabled: target !== null,
    staleTime: 0,
    gcTime: 0,
    retry: false,
  })
}

/** The published site a refused move would have taken offline, if that is why it was refused. */
export function siteOfflineOf(error: unknown): string | null {
  if (!isApiError(error, 409) || error.code !== 'page.site_offline_confirmation_required') {
    return null
  }
  const site = error.params.site_offline
  return typeof site === 'string' ? site : null
}

/** The change a refused move carries (409 `page.widening_confirmation_required`), if any. */
export function wideningOf(error: unknown): Schemas['ContentMoveChange'] | null {
  // Who gains access, or a site going offline: either way the fresh preview is shown again.
  if (
    !isApiError(error, 409) ||
    !/\.(widening|site_offline)_confirmation_required$/.test(String(error.code))
  ) {
    return null
  }
  const change = error.params.move_change
  return change && typeof change === 'object' ? (change as Schemas['ContentMoveChange']) : null
}

/** The files the pages show go along with them to another project: both lists change. */
function invalidateMovedFiles(
  queryClient: QueryClient,
  change: Schemas['ContentMoveChange'] | null | undefined,
) {
  if (!change) return
  invalidateFiles(queryClient, change.from_project_id)
  invalidateFiles(queryClient, change.to_project_id)
}

export function useMovePage() {
  const queryClient = useQueryClient()
  const invalidateRules = useInvalidateRules()
  const { t } = useTranslation('sidebar')
  const offerUndo = useSidebarUndo()
  return useMutation({
    mutationFn: ({
      pageId,
      target,
      confirmWidening = false,
      confirmSiteOffline = false,
    }: {
      pageId: string
      target: MoveTarget
      /** Sent only once the person saw who gains access. */
      confirmWidening?: boolean
      /** Whether the person saw that the project's published site goes offline. */
      confirmSiteOffline?: boolean
    }) =>
      unwrap(
        api.POST('/api/v1/pages/{page_id}/move', {
          params: { path: { page_id: pageId } },
          body: {
            ...moveBody(target),
            confirm_widening: confirmWidening,
            confirm_site_offline: confirmSiteOffline,
            remember: true,
          },
        }),
      ),
    onMutate: ({ pageId, target }) => {
      const isCurrent = guardHistoryResponse(queryClient)
      void queryClient.cancelQueries({ queryKey: pageKeys.all })
      moveTreeNode(queryClient, pageId, target)
      return isCurrent
    },
    onSuccess: ({ undo_token: token, move_change: change }, { pageId, target }, isCurrent) => {
      if (!isCurrent?.()) return
      invalidateMovedFiles(queryClient, change)
      invalidateProjectSites(queryClient)
      void invalidateSubpageValues(queryClient)
      if (target.projectId) void invalidateRules()
      const scope = sidebarUndoKey(queryClient)
      const replay =
        (token: string): ReplayAction =>
        async () => {
          const isCurrent = guardHistoryResponse(queryClient)
          try {
            const moved = await unwrap(
              api.POST('/api/v1/pages/{page_id}/move', {
                params: {
                  path: { page_id: pageId },
                  header: undoReplayHeaders(queryClient, scope),
                },
                // Undo never takes a published site offline unannounced: it is refused instead.
                body: { parent_id: null, undo_token: token, confirm_site_offline: false },
              }),
            )
            if (!isCurrent()) return false
            rememberUndoReplay(queryClient, scope, moved.undo_replay)
            invalidateMovedFiles(queryClient, moved.move_change)
            invalidateProjectSites(queryClient)
            void invalidateSubpageValues(queryClient)
            if (target.projectId) void invalidateRules()
            if (moved.undo_token) return replay(moved.undo_token)
          } finally {
            if (isCurrent()) void invalidatePages(queryClient)
          }
        }
      if (token) offerUndo({ title: t('toast.itemMoved') }, replay(token))
    },
    onSettled: (_data, _error, _variables, isCurrent) => {
      if (isCurrent?.()) return invalidatePages(queryClient)
    },
  })
}

/** Copies a page (a doc or a database) next to the original, optionally with what is under it. */
export function useDuplicatePage() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: ({ pageId, includeSubpages }: { pageId: string; includeSubpages: boolean }) =>
      unwrap(
        api.POST('/api/v1/pages/{page_id}/duplicate', {
          params: { path: { page_id: pageId } },
          body: { include_subpages: includeSubpages },
        }),
      ),
    onSuccess: (copy) => {
      queryClient.setQueryData(pageKeys.page(copy.id), copy)
      projectActivityEdited(copy.project_id)
      void invalidatePages(queryClient)
      if (copy.parent_id) void invalidateSubpageValues(queryClient)
    },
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
      void invalidateSubpageValues(queryClient)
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
    onMutate: async (pageId) => {
      await queryClient.cancelQueries({ queryKey: ['pages', 'children'] })
      return removeTreeNode(queryClient, pageId)
    },
    onError: (_error, _pageId, putBack) => putBack?.(),
    onSuccess: () => void invalidateSubpageValues(queryClient),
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
    onSuccess: (page) => {
      projectActivityEdited(page.project_id)
      void invalidateSubpageValues(queryClient)
    },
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

export function useRevisionComparison(pageId: string, from: string, to: string | null) {
  return useQuery({
    queryKey: [...pageKeys.revisions(pageId), 'comparison', from, to],
    queryFn: () =>
      unwrap(
        api.GET('/api/v1/pages/{page_id}/revision-comparison', {
          params: {
            path: { page_id: pageId },
            query: { from_revision_id: from, to_revision_id: to ?? undefined },
          },
        }),
      ),
  })
}

export function useRestoreRevisionBlock(pageId: string, revisionId: string) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (body: Schemas['PageRevisionBlockRestore']) =>
      unwrap(
        api.POST('/api/v1/pages/{page_id}/revisions/{revision_id}/restore-block', {
          params: { path: { page_id: pageId, revision_id: revisionId } },
          body,
        }),
      ),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: pageKeys.revisions(pageId) })
    },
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
    onSuccess: () =>
      Promise.all([
        queryClient.invalidateQueries({ queryKey: pageKeys.revisions(pageId) }),
        queryClient.invalidateQueries({ queryKey: pageKeys.page(pageId) }),
      ]),
  })
}

export function usePageOwners(pageId: string, enabled: boolean) {
  return useQuery({
    queryKey: ['pages', 'eligible-owners', pageId],
    queryFn: () =>
      unwrap(
        api.GET('/api/v1/pages/{page_id}/eligible-owners', {
          params: { path: { page_id: pageId } },
        }),
      ),
    enabled,
  })
}

export function useSetPageOwner(pageId: string) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (ownerId: string | null) =>
      unwrap(
        api.PUT('/api/v1/pages/{page_id}/owner', {
          params: { path: { page_id: pageId } },
          body: { owner_id: ownerId },
        }),
      ),
    onSuccess: (page) => queryClient.setQueryData(pageKeys.page(page.id), page),
  })
}

export function useVerifyPage() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (pageId: string) =>
      unwrap(
        api.POST('/api/v1/pages/{page_id}/verification', {
          params: { path: { page_id: pageId } },
        }),
      ),
    onSuccess: (page) => {
      queryClient.setQueryData(pageKeys.page(page.id), page)
      void queryClient.invalidateQueries({ queryKey: ['health', 'stale'] })
      void queryClient.invalidateQueries({ queryKey: ['search'] })
      void queryClient.invalidateQueries({ queryKey: ['ask', 'conversation'] })
    },
  })
}

export type PageSummary = Schemas['SummaryOut']
export type DerivedSource = Schemas['DerivedSource']

const summaryKey = (pageId: string) => ['pages', 'summary', pageId] as const

/** The page as a summary: its sources the reader can read, a redo asked, a source changed. */
export function usePageSummary(pageId: string, enabled = true) {
  return useQuery({
    queryKey: summaryKey(pageId),
    queryFn: () =>
      unwrap(api.GET('/api/v1/pages/{page_id}/summary', { params: { path: { page_id: pageId } } })),
    enabled,
  })
}

function useSummaryChanged(pageId: string) {
  const queryClient = useQueryClient()
  return (summary: PageSummary) => {
    queryClient.setQueryData(summaryKey(pageId), summary)
    void queryClient.invalidateQueries({ queryKey: ['search'] })
    void queryClient.invalidateQueries({ queryKey: ['ask', 'conversation'] })
  }
}

export function useSetPageSources(pageId: string) {
  const changed = useSummaryChanged(pageId)
  return useMutation({
    mutationFn: (sourceIds: string[]) =>
      unwrap(
        api.PUT('/api/v1/pages/{page_id}/summary/sources', {
          params: { path: { page_id: pageId } },
          body: { source_ids: sourceIds },
        }),
      ),
    onSuccess: changed,
  })
}

export function useRequestPageRedo(pageId: string) {
  const changed = useSummaryChanged(pageId)
  return useMutation({
    mutationFn: (note: string | null) =>
      unwrap(
        api.POST('/api/v1/pages/{page_id}/summary/redo', {
          params: { path: { page_id: pageId } },
          body: { note },
        }),
      ),
    onSuccess: changed,
  })
}

export function useConfirmPageSummary(pageId: string) {
  const changed = useSummaryChanged(pageId)
  return useMutation({
    mutationFn: () =>
      unwrap(
        api.POST('/api/v1/pages/{page_id}/summary/confirm', {
          params: { path: { page_id: pageId } },
        }),
      ),
    onSuccess: changed,
  })
}
