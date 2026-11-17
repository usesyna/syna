import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import type { QueryClient } from '@tanstack/react-query'
import { api, ApiError, unwrap } from '@/api/client'
import type { Schemas } from '@/api/client'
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
export function useWhiteboards(projectId: string, enabled = true) {
  return useQuery({
    queryKey: whiteboardKeys.list(projectId),
    queryFn: () => fetchWhiteboards(projectId),
    enabled,
    staleTime: 30_000,
  })
}

export function fetchWhiteboard(whiteboardId: string): Promise<Whiteboard> {
  return unwrap(
    api.GET('/api/v1/whiteboards/{whiteboard_id}', {
      params: { path: { whiteboard_id: whiteboardId } },
    }),
  )
}

export function useWhiteboard(
  whiteboardId: string | undefined,
  options: { refetchInterval?: number } = {},
) {
  return useQuery({
    queryKey: whiteboardKeys.board(whiteboardId ?? ''),
    queryFn: () => fetchWhiteboard(whiteboardId!),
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

function removeCached(queryClient: QueryClient, whiteboardId: string) {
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
    mutationFn: ({ projectId, title = '' }: { projectId: string; title?: string }) =>
      unwrap(
        api.POST('/api/v1/projects/{project_id}/whiteboards', {
          params: { path: { project_id: projectId } },
          body: { title },
        }),
      ),
    onSuccess: (board) => {
      queryClient.setQueryData(whiteboardKeys.board(board.id), board)
      void invalidateWhiteboards(queryClient)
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
    onSettled: () => invalidateWhiteboards(queryClient),
  })
}

/** The dry run of a move: who would gain access to the whiteboard in the other project. */
export function useWhiteboardMovePreview(whiteboardId: string, projectId: string | null) {
  return useQuery({
    queryKey: ['whiteboards', 'move-preview', whiteboardId, projectId] as const,
    queryFn: () =>
      unwrap(
        api.POST('/api/v1/whiteboards/{whiteboard_id}/move', {
          params: { path: { whiteboard_id: whiteboardId } },
          body: { project_id: projectId!, dry_run: true },
        }),
      ),
    enabled: projectId !== null,
    staleTime: 0,
    gcTime: 0,
    retry: false,
  })
}

export function useMoveWhiteboard() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: ({
      whiteboardId,
      projectId,
      confirmWidening = false,
    }: {
      whiteboardId: string
      projectId: string
      /** Sent only once the person saw who gains access. */
      confirmWidening?: boolean
    }) =>
      unwrap(
        api.POST('/api/v1/whiteboards/{whiteboard_id}/move', {
          params: { path: { whiteboard_id: whiteboardId } },
          body: { project_id: projectId, confirm_widening: confirmWidening },
        }),
      ),
    onSuccess: (board) => queryClient.setQueryData(whiteboardKeys.board(board.id), board),
    onSettled: () => invalidateWhiteboards(queryClient),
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
    onMutate: async (whiteboardId) => {
      await queryClient.cancelQueries({ queryKey: ['whiteboards', 'list'] })
      removeCached(queryClient, whiteboardId)
    },
    onSettled: () => invalidateWhiteboards(queryClient),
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
    onSettled: () => invalidateWhiteboards(queryClient),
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

/** The scene as stored, for a board that is not open for editing (in the trash). */
export function fetchScene(whiteboardId: string) {
  return unwrap(
    api.GET('/api/v1/whiteboards/{whiteboard_id}/scene', {
      params: { path: { whiteboard_id: whiteboardId } },
    }),
  )
}

/** Where the preview image of a whiteboard is read; `version` refreshes it after edits. */
export function previewUrl(board: Pick<Whiteboard, 'id' | 'version'>): string {
  return `/api/v1/whiteboards/${encodeURIComponent(board.id)}/preview?v=${board.version}`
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

/** Stores the preview drawn here, a PNG or an SVG of at most 512 KiB. */
export async function uploadPreview(whiteboardId: string, image: Blob): Promise<void> {
  const response = await fetch(`/api/v1/whiteboards/${encodeURIComponent(whiteboardId)}/preview`, {
    method: 'PUT',
    credentials: 'include',
    headers: { 'Content-Type': image.type },
    body: image,
  })
  if (!response.ok) throw new ApiError(response.status)
}
