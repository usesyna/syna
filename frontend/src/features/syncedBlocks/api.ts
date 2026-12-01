import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api, isApiError, unwrap } from '@/api/client'
import type { Schemas } from '@/api/client'
import { hasCapability, useInstance } from '@/api/hooks'
import { failureOf } from '@/features/embeds/parts'

export type SyncedBlock = Schemas['SyncedBlockOut']
export type SyncedBlockChoice = Schemas['SyncedBlockChoice']
export type SyncedBlockRevision = Schemas['SyncedBlockRevisionOut']
export type SyncedBlockDetach = Schemas['SyncedBlockDetach']

/** Query keys of synced blocks. Everything starts with 'synced-blocks'. */
export const syncedBlockKeys = {
  all: ['synced-blocks'] as const,
  block: (id: string) => ['synced-blocks', 'block', id] as const,
  /** `opened`: when the picker opened, so that each opening reads its own. */
  choices: (workspaceId: string, query: string, opened: number) =>
    ['synced-blocks', 'choices', workspaceId, query, opened] as const,
  revisions: (id: string) => ['synced-blocks', 'revisions', id] as const,
  /** `opened`: when the history opened, so that each opening reads its own. */
  history: (id: string, opened: number) => ['synced-blocks', 'revisions', id, opened] as const,
  detach: (id: string, pageId: string) => ['synced-blocks', 'detach', id, pageId] as const,
}

/** Whether the instance turns synced blocks on (`SYNA_SYNCED_BLOCKS_ENABLED`). */
export function useSyncedBlocksEnabled(): boolean {
  return hasCapability(useInstance().data, 'synced_blocks')
}

/** How long an answer of the server stands for the reader's access to a synced block. */
export const SYNCED_FRESH_MS = 20_000

// When each visit of a page began, by the editor that shows it: a new visit has its own.
const visits = new WeakMap<object, number>()

/** When the visit of the page shown by `editor` began. */
export function visitOf(editor: object): number {
  let start = visits.get(editor)
  if (start === undefined) {
    start = Date.now()
    visits.set(editor, start)
  }
  return start
}

/**
 * The content of a synced block, for a reader of its original page. Anyone else gets a 404,
 * which never changes on a retry. Other pages may change it, and the reader may lose access
 * to the original: it is read again every {@link SYNCED_FRESH_MS}, in a tab in the background
 * too. The block shows only an answer read during this visit of the page, which began at
 * `since` (`isAuthorized`): one kept from before, even a second before, is read again first.
 */
export function useSyncedBlock(id: string, since: number, enabled = true) {
  const query = useQuery({
    queryKey: syncedBlockKeys.block(id),
    queryFn: () =>
      unwrap(api.GET('/api/v1/synced-blocks/{block_id}', { params: { path: { block_id: id } } })),
    enabled: enabled && Boolean(id),
    retry: (count, error) => failureOf(error) === 'other' && count < 2,
    refetchInterval: SYNCED_FRESH_MS,
    refetchIntervalInBackground: true,
    staleTime: ({ state }) => (state.dataUpdatedAt > since ? SYNCED_FRESH_MS : 0),
  })
  return { ...query, isAuthorized: query.isSuccess && query.dataUpdatedAt > since }
}

/** The synced blocks this person can read in a workspace, matching the query: read for each
 * opening of the picker, at `opened`, never shown from an earlier one, nor kept after. */
export function useSyncedBlockChoices(
  workspaceId: string | undefined,
  query: string,
  opened: number,
) {
  return useQuery({
    queryKey: syncedBlockKeys.choices(workspaceId ?? '', query, opened),
    queryFn: ({ signal }) =>
      unwrap(
        api.GET('/api/v1/workspaces/{workspace_id}/synced-blocks', {
          params: { path: { workspace_id: workspaceId! }, query: { q: query } },
          signal,
        }),
      ),
    enabled: Boolean(workspaceId),
    placeholderData: (previous) => previous,
    gcTime: 0,
  })
}

/** The history of a synced block: read for each opening, at `opened`, never shown from an
 * earlier one, nor kept after. */
export function useSyncedBlockRevisions(id: string, opened: number) {
  return useQuery({
    queryKey: syncedBlockKeys.history(id, opened),
    queryFn: () =>
      unwrap(
        api.GET('/api/v1/synced-blocks/{block_id}/revisions', {
          params: { path: { block_id: id } },
        }),
      ),
    gcTime: 0,
  })
}

/** Whether the content may become ordinary text of the page, asked each time it is opened. */
export function useDetachCheck(id: string, pageId: string) {
  return useQuery({
    queryKey: syncedBlockKeys.detach(id, pageId),
    queryFn: () =>
      unwrap(
        api.GET('/api/v1/synced-blocks/{block_id}/detach', {
          params: { path: { block_id: id }, query: { page_id: pageId } },
        }),
      ),
    staleTime: 0,
    gcTime: 0,
  })
}

export interface SyncedBlockMaking {
  pageId: string
  /** The block where the slash menu was opened: the new block goes in its place or after it. */
  anchorId?: string
  /** Blocks of text of the page, side by side: the new block takes their text and place. */
  replaceIds?: string[]
  /** With `replaceIds`, their text as this person sees it: nothing is made from other text. */
  seen?: { title: string; lines: string[] }
}

// The page's own edits reach the server through its room, apart from this request: a
// block just written may not be there yet when it is asked for.
const MISSING_RETRY_MS = 800

function makeSyncedBlock({ pageId, anchorId, replaceIds, seen }: SyncedBlockMaking) {
  return unwrap(
    api.POST('/api/v1/pages/{page_id}/synced-blocks', {
      params: { path: { page_id: pageId } },
      body: { anchor_id: anchorId ?? null, replace_ids: replaceIds ?? [], ...seen },
    }),
  )
}

/**
 * Makes a synced block whose original is the page and shows it there, in one change of the
 * page made by the server: nothing is made when the page cannot show it.
 */
export function useCreateSyncedBlock() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: async (making: SyncedBlockMaking) => {
      try {
        return await makeSyncedBlock(making)
      } catch (error) {
        const late =
          isApiError(error, 409) &&
          (error.code === 'synced_block.blocks_missing' ||
            error.code === 'synced_block.blocks_changed')
        if (!late) throw error
        await new Promise((resolve) => setTimeout(resolve, MISSING_RETRY_MS))
        return makeSyncedBlock(making)
      }
    },
    onSuccess: ({ block }) => queryClient.setQueryData(syncedBlockKeys.block(block.id), block),
  })
}

export function useUpdateSyncedBlock(id: string) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (body: Schemas['SyncedBlockUpdate']) =>
      unwrap(
        api.PUT('/api/v1/synced-blocks/{block_id}', {
          params: { path: { block_id: id } },
          body,
        }),
      ),
    onSuccess: (block) => {
      queryClient.setQueryData(syncedBlockKeys.block(id), block)
      void queryClient.invalidateQueries({ queryKey: syncedBlockKeys.revisions(id) })
    },
  })
}

/** Restores a revision over `baseVersion`, the newest version the person saw: 409 when the
 * block changed since, so a stale dialog never overwrites what was saved meanwhile. */
export function useRestoreSyncedBlock(id: string) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: ({ revisionId, baseVersion }: { revisionId: string; baseVersion: number }) =>
      unwrap(
        api.POST('/api/v1/synced-blocks/{block_id}/revisions/{revision_id}/restore', {
          params: { path: { block_id: id, revision_id: revisionId } },
          body: { base_version: baseVersion },
        }),
      ),
    onSuccess: (block) => {
      queryClient.setQueryData(syncedBlockKeys.block(id), block)
      void queryClient.invalidateQueries({ queryKey: syncedBlockKeys.revisions(id) })
    },
  })
}

/**
 * Makes the content ordinary text of the page in place of the block that shows it there,
 * as one change the server makes and checks right before (the version the person saw, who
 * reads the page, whether it is published): the browser writes nothing of the content.
 */
export function useDetachSyncedBlock(id: string) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (body: Schemas['SyncedBlockDetachRequest']) =>
      unwrap(
        api.POST('/api/v1/synced-blocks/{block_id}/detach', {
          params: { path: { block_id: id } },
          body,
        }),
      ),
    onSettled: () => queryClient.invalidateQueries({ queryKey: syncedBlockKeys.block(id) }),
  })
}
