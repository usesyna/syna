import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { sidebarUndoKey, useSidebarUndo } from '@/features/sidebar/undo'
import type { ReplayAction } from '@/features/databases/undoOffer'
import { guardHistoryResponse, rememberUndoReplay, undoReplayHeaders } from '@/lib/historyOwner'

import { useSyncExternalStore } from 'react'
import type { QueryClient } from '@tanstack/react-query'
import { api, ApiError, unwrap } from '@/api/client'
import type { Schemas } from '@/api/client'
import { moveTreeNode } from '@/features/pages/api'
import type { MoveTarget } from '@/features/pages/api'
import type { FileReference } from './board/binding'

export type Whiteboard = Schemas['WhiteboardOut']
export type TrashedWhiteboard = Schemas['WhiteboardTrashed']
export type WhiteboardLevelChange = Schemas['WhiteboardLevelChange']

/** Query keys of the whiteboards domain. Everything starts with 'whiteboards'. */
export const whiteboardKeys = {
  all: ['whiteboards'] as const,
  list: (projectId: string) => ['whiteboards', 'list', projectId] as const,
  board: (whiteboardId: string) => ['whiteboards', 'board', whiteboardId] as const,
  trash: (projectId: string) => ['whiteboards', 'trash', projectId] as const,
  cards: (whiteboardId: string) => ['whiteboards', 'cards', whiteboardId] as const,
}

/** Refreshes every list, board and trash of whiteboards. */
export function invalidateWhiteboards(queryClient: QueryClient): Promise<void> {
  return queryClient.invalidateQueries({ queryKey: whiteboardKeys.all })
}

function fetchWhiteboards(projectId: string): Promise<Whiteboard[]> {
  return unwrap(
    api.GET('/api/v1/projects/{project_id}/whiteboards', {
      params: { path: { project_id: projectId } },
    }),
  )
}

/** The whiteboards of a project this person can open, most recently changed first. */
export function useWhiteboards(projectId: string, enabled = true, watchPreviews = false) {
  return useQuery({
    queryKey: whiteboardKeys.list(projectId),
    queryFn: () => fetchWhiteboards(projectId),
    enabled,
    staleTime: 30_000,
    refetchInterval: watchPreviews
      ? (query) => (query.state.data?.some((board) => board.preview_pending) ? 3_000 : false)
      : false,
  })
}

export function fetchWhiteboard(whiteboardId: string): Promise<Whiteboard> {
  return unwrap(
    api.GET('/api/v1/whiteboards/{whiteboard_id}', {
      params: { path: { whiteboard_id: whiteboardId } },
    }),
  )
}

export function whiteboardQueryOptions(whiteboardId: string) {
  return {
    queryKey: whiteboardKeys.board(whiteboardId),
    queryFn: () => fetchWhiteboard(whiteboardId),
    staleTime: 10_000,
  }
}

export function useWhiteboard(
  whiteboardId: string | undefined,
  options: { refetchInterval?: number } = {},
) {
  return useQuery({
    ...whiteboardQueryOptions(whiteboardId ?? ''),
    enabled: Boolean(whiteboardId),
    refetchInterval: options.refetchInterval,
  })
}

/** Changes a whiteboard in every cached list and in its own entry, before the server answers. */
function patchCached(queryClient: QueryClient, whiteboardId: string, patch: Partial<Whiteboard>) {
  for (const [key, list] of queryClient.getQueriesData<Whiteboard[]>({
    queryKey: ['whiteboards', 'list'],
  })) {
    if (list) {
      queryClient.setQueryData(
        key,
        list.map((board) => (board.id === whiteboardId ? { ...board, ...patch } : board)),
      )
    }
  }
  queryClient.setQueryData<Whiteboard>(whiteboardKeys.board(whiteboardId), (board) =>
    board ? { ...board, ...patch } : board,
  )
}

/** Whiteboards nested under a page are listed with its children too. */
function invalidateBoth(queryClient: QueryClient) {
  return Promise.all([
    invalidateWhiteboards(queryClient),
    queryClient.invalidateQueries({ queryKey: ['pages'] }),
  ])
}

function removeCached(queryClient: QueryClient, whiteboardId: string) {
  for (const [key, list] of queryClient.getQueriesData<{ id: string }[]>({
    queryKey: ['pages', 'children'],
  })) {
    if (list) {
      queryClient.setQueryData(
        key,
        list.filter((node) => node.id !== whiteboardId),
      )
    }
  }
  for (const [key, list] of queryClient.getQueriesData<Whiteboard[]>({
    queryKey: ['whiteboards', 'list'],
  })) {
    if (list) {
      queryClient.setQueryData(
        key,
        list.filter((board) => board.id !== whiteboardId),
      )
    }
  }
}

export function useCreateWhiteboard() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: ({
      projectId,
      title = '',
      parentPageId = null,
    }: {
      projectId: string
      title?: string
      /** The page it is nested under, placed last there; null for the top level. */
      parentPageId?: string | null
    }) =>
      unwrap(
        api.POST('/api/v1/projects/{project_id}/whiteboards', {
          params: { path: { project_id: projectId } },
          body: { title, parent_page_id: parentPageId },
        }),
      ),
    onSuccess: (board) => {
      queryClient.setQueryData(whiteboardKeys.board(board.id), board)
      // The page it is nested under shows it in the tree.
      void invalidateBoth(queryClient)
    },
  })
}

export function useSetWhiteboardIcon(whiteboardId: string) {
  const queryClient = useQueryClient()
  return useMutation({
    scope: { id: `whiteboard-icon:${whiteboardId}` },
    mutationFn: (icon: string | null) =>
      unwrap(
        api.PATCH('/api/v1/whiteboards/{whiteboard_id}', {
          params: { path: { whiteboard_id: whiteboardId } },
          body: { icon },
        }),
      ),
    onSuccess: (board) => {
      patchCached(queryClient, board.id, { icon: board.icon })
      void invalidateBoth(queryClient)
      void queryClient.invalidateQueries({ queryKey: ['favourites'] })
      void queryClient.invalidateQueries({ queryKey: ['search'] })
      void queryClient.invalidateQueries({ queryKey: ['graph'] })
      void queryClient.invalidateQueries({
        queryKey: ['messaging', 'reference', 'whiteboard', board.id],
      })
    },
  })
}

export function useRenameWhiteboard() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: ({ whiteboardId, title }: { whiteboardId: string; title: string }) =>
      unwrap(
        api.PATCH('/api/v1/whiteboards/{whiteboard_id}', {
          params: { path: { whiteboard_id: whiteboardId } },
          body: { title },
        }),
      ),
    onMutate: async ({ whiteboardId, title }) => {
      await queryClient.cancelQueries({ queryKey: whiteboardKeys.all })
      patchCached(queryClient, whiteboardId, { title })
    },
    onSuccess: (board) => queryClient.setQueryData(whiteboardKeys.board(board.id), board),
    onSettled: () => invalidateBoth(queryClient),
  })
}

function moveBody(target: MoveTarget) {
  return {
    project_id: target.projectId ?? null,
    parent_page_id: target.parentId,
    before_id: target.beforeId,
  }
}

/** What moving the whiteboard would change, without moving it: who gains access across projects. */
export function previewWhiteboardMove(whiteboardId: string, target: MoveTarget) {
  return unwrap(
    api.POST('/api/v1/whiteboards/{whiteboard_id}/move', {
      params: { path: { whiteboard_id: whiteboardId } },
      body: { ...moveBody(target), dry_run: true },
    }),
  )
}

/** Moves a whiteboard to a page, the top level of a project, or another place among siblings. */
export function useMoveWhiteboard() {
  const queryClient = useQueryClient()
  const { t } = useTranslation('sidebar')
  const offerUndo = useSidebarUndo()
  return useMutation({
    mutationFn: ({
      whiteboardId,
      target,
      confirmWidening = false,
    }: {
      whiteboardId: string
      target: MoveTarget
      /** Sent only once the person saw who gains access. */
      confirmWidening?: boolean
      /** What the toast offering Undo says: where the whiteboard went, else a generic line. */
      toast?: string
    }) =>
      unwrap(
        api.POST('/api/v1/whiteboards/{whiteboard_id}/move', {
          params: { path: { whiteboard_id: whiteboardId } },
          body: { ...moveBody(target), confirm_widening: confirmWidening, remember: true },
        }),
      ),
    onMutate: ({ whiteboardId, target }) => {
      const isCurrent = guardHistoryResponse(queryClient)
      void queryClient.cancelQueries({ queryKey: ['pages', 'children'] })
      moveTreeNode(queryClient, whiteboardId, target)
      return isCurrent
    },
    onSuccess: ({ undo_token: token }, { whiteboardId, toast }, isCurrent) => {
      if (!isCurrent?.()) return

      const scope = sidebarUndoKey(queryClient)
      const replay =
        (token: string): ReplayAction =>
        async () => {
          const isCurrent = guardHistoryResponse(queryClient)
          try {
            const moved = await unwrap(
              api.POST('/api/v1/whiteboards/{whiteboard_id}/move', {
                params: {
                  path: { whiteboard_id: whiteboardId },
                  header: undoReplayHeaders(queryClient, scope),
                },
                body: { undo_token: token },
              }),
            )
            if (!isCurrent()) return false
            rememberUndoReplay(queryClient, scope, moved.undo_replay)

            if (moved.undo_token) return replay(moved.undo_token)
          } finally {
            if (isCurrent()) void invalidateBoth(queryClient)
          }
        }
      if (token) offerUndo({ title: toast ?? t('toast.itemMoved') }, replay(token))
    },
    onSettled: (_data, _error, _variables, isCurrent) => {
      if (isCurrent?.()) return invalidateBoth(queryClient)
    },
  })
}

export function useTrashWhiteboard() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (whiteboardId: string) =>
      unwrap(
        api.DELETE('/api/v1/whiteboards/{whiteboard_id}', {
          params: { path: { whiteboard_id: whiteboardId } },
        }),
      ),
    onSuccess: async (_, whiteboardId) => {
      await queryClient.cancelQueries({ queryKey: ['whiteboards', 'list'] })
      await queryClient.cancelQueries({ queryKey: ['pages', 'children'] })
      removeCached(queryClient, whiteboardId)
    },
    onSettled: () => invalidateBoth(queryClient),
  })
}

export function useRestoreWhiteboard() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (whiteboardId: string) =>
      unwrap(
        api.POST('/api/v1/whiteboards/{whiteboard_id}/restore', {
          params: { path: { whiteboard_id: whiteboardId } },
        }),
      ),
    onSettled: () => invalidateBoth(queryClient),
  })
}

export function usePurgeWhiteboard() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (whiteboardId: string) =>
      unwrap(
        api.POST('/api/v1/whiteboards/{whiteboard_id}/purge', {
          params: { path: { whiteboard_id: whiteboardId } },
        }),
      ),
    onSettled: () => invalidateWhiteboards(queryClient),
  })
}

/** Trashed whiteboards of a project, for editors; a 403 for readers. */
export function useWhiteboardTrash(projectId: string | undefined) {
  return useQuery({
    queryKey: whiteboardKeys.trash(projectId ?? ''),
    queryFn: () =>
      unwrap(
        api.GET('/api/v1/projects/{project_id}/whiteboard-trash', {
          params: { path: { project_id: projectId! } },
        }),
      ),
    enabled: Boolean(projectId),
  })
}

export function useChangeWhiteboardLevel(whiteboardId: string) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (body: Schemas['WhiteboardLevelUpdate']) =>
      unwrap(
        api.PUT('/api/v1/whiteboards/{whiteboard_id}/level', {
          params: { path: { whiteboard_id: whiteboardId } },
          body,
        }),
      ),
    onSuccess: (outcome) => {
      if (!outcome.applied) return
      queryClient.setQueryData(whiteboardKeys.board(whiteboardId), outcome.whiteboard)
      void invalidateWhiteboards(queryClient)
    },
  })
}

/** Who would gain or lose access with a level, without changing anything. */
export function useWhiteboardLevelPreview(whiteboardId: string, levelRank: number | null) {
  return useQuery({
    queryKey: ['whiteboards', 'level-preview', whiteboardId, levelRank] as const,
    queryFn: () =>
      unwrap(
        api.PUT('/api/v1/whiteboards/{whiteboard_id}/level', {
          params: { path: { whiteboard_id: whiteboardId } },
          body: { level_rank: levelRank!, dry_run: true, confirm_lowering: false },
        }),
      ),
    enabled: levelRank !== null,
    staleTime: 0,
    gcTime: 0,
  })
}

/** The latest stored scene, including its version. */
export function fetchScene(whiteboardId: string, signal?: AbortSignal) {
  return unwrap(
    api.GET('/api/v1/whiteboards/{whiteboard_id}/scene', {
      params: { path: { whiteboard_id: whiteboardId } },
      signal,
    }),
  )
}

/*
 * When this tab last stored a preview of each board. A preview is drawn after the scene was
 * stored, so the board's version alone can name an image the page already holds from before.
 */
const previewsSaved = new Map<string, number>()
const previewListeners = new Set<() => void>()

function previewSaved(whiteboardId: string) {
  previewsSaved.set(whiteboardId, Date.now())
  for (const listener of previewListeners) listener()
}

function subscribePreviews(listener: () => void) {
  previewListeners.add(listener)
  return () => {
    previewListeners.delete(listener)
  }
}

/** Where the preview image of a whiteboard is read; `version` refreshes it after edits. */
export function previewUrl(board: Pick<Whiteboard, 'id' | 'version'>, saved?: number): string {
  const url = `/api/v1/whiteboards/${encodeURIComponent(board.id)}/preview?v=${board.version}`
  return saved ? `${url}&s=${saved}` : url
}

/** The preview's address, which changes as soon as this tab stores a new preview of the board. */
export function usePreviewUrl(board: Pick<Whiteboard, 'id' | 'version'>): string {
  const saved = useSyncExternalStore(subscribePreviews, () => previewsSaved.get(board.id))
  return previewUrl(board, saved)
}

/**
 * Uploads an image of the scene at the level of the whiteboard, reporting
 * progress from 0 to 1; resolves to the reference to put in the document.
 */
export function uploadImage(
  whiteboardId: string,
  file: Blob,
  name: string,
  onProgress: (fraction: number) => void,
): Promise<FileReference> {
  return new Promise((resolve, reject) => {
    const body = new FormData()
    body.append('file', file, name)
    const request = new XMLHttpRequest()
    request.open('POST', `/api/v1/whiteboards/${encodeURIComponent(whiteboardId)}/images`)
    request.withCredentials = true
    request.upload.onprogress = (event) => {
      if (event.lengthComputable) onProgress(event.loaded / event.total)
    }
    request.onload = () => {
      if (request.status === 201) {
        const image = JSON.parse(request.responseText) as Schemas['WhiteboardImage']
        resolve({
          attachmentId: image.file.attachmentId,
          mimeType: image.file.mimeType,
          created: image.file.created || Date.now(),
        })
      } else {
        reject(new ApiError(request.status))
      }
    }
    request.onerror = () => reject(new ApiError(0))
    request.send(body)
  })
}

/** Copies an existing image into this board after checking the source's access scope. */
export async function copyImage(
  whiteboardId: string,
  attachmentId: string,
): Promise<FileReference> {
  const image = await unwrap(
    api.POST('/api/v1/whiteboards/{whiteboard_id}/images/{attachment_id}/copy', {
      params: { path: { whiteboard_id: whiteboardId, attachment_id: attachmentId } },
    }),
  )
  return { ...image.file, created: image.file.created ?? 0 }
}

/** Stores the preview drawn here, a PNG or an SVG of at most 512 KiB. */
export async function uploadPreview(
  whiteboardId: string,
  image: Blob,
  version: number,
  sceneHash: string,
  signal: AbortSignal,
): Promise<void> {
  const query = new URLSearchParams({ version: String(version), scene_hash: sceneHash })
  const response = await fetch(
    `/api/v1/whiteboards/${encodeURIComponent(whiteboardId)}/preview?${query}`,
    {
      method: 'PUT',
      credentials: 'include',
      headers: { 'Content-Type': image.type },
      body: image,
      signal,
    },
  )
  if (!response.ok) throw new ApiError(response.status)
  previewSaved(whiteboardId)
}
