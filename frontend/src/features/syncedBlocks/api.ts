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
  choices: (workspaceId: string, query: string) =>
    ['synced-blocks', 'choices', workspaceId, query] as const,
  revisions: (id: string) => ['synced-blocks', 'revisions', id] as const,
  detach: (id: string, pageId: string) => ['synced-blocks', 'detach', id, pageId] as const,
}

/** Whether the instance turns synced blocks on (`SYNA_SYNCED_BLOCKS_ENABLED`). */
export function useSyncedBlocksEnabled(): boolean {
  return hasCapability(useInstance().data, 'synced_blocks')
}

/** How long an answer of the server stands for the reader's access to a synced block. */
export const SYNCED_FRESH_MS = 20_000

/**
 * The content of a synced block, for a reader of its original page. Anyone else gets a 404,
 * which never changes on a retry. Other pages may change it, and the reader may lose access
 * to the original: it is read again every {@link SYNCED_FRESH_MS}, in a tab in the background
 * too. An answer older than that is stale: the block shows it only once read again
 * (`isAuthorized`).
 */
export function useSyncedBlock(id: string, enabled = true) {
  const query = useQuery({
    queryKey: syncedBlockKeys.block(id),
    queryFn: () =>
      unwrap(api.GET('/api/v1/synced-blocks/{block_id}', { params: { path: { block_id: id } } })),
    enabled: enabled && Boolean(id),
    retry: (count, error) => failureOf(error) === 'other' && count < 2,
    refetchInterval: SYNCED_FRESH_MS,
    refetchIntervalInBackground: true,
    staleTime: SYNCED_FRESH_MS,
  })
  return { ...query, isAuthorized: !query.isStale || query.isFetchedAfterMount }
}

/** The synced blocks this person can read in a workspace, matching the query. */
export function useSyncedBlockChoices(workspaceId: string | undefined, query: string) {
  return useQuery({
    queryKey: syncedBlockKeys.choices(workspaceId ?? '', query),
    queryFn: ({ signal }) =>
      unwrap(
        api.GET('/api/v1/workspaces/{workspace_id}/synced-blocks', {
          params: { path: { workspace_id: workspaceId! }, query: { q: query } },
          signal,
        }),
      ),
    enabled: Boolean(workspaceId),
    placeholderData: (previous) => previous,
  })
}

export function useSyncedBlockRevisions(id: string) {
  return useQuery({
    queryKey: syncedBlockKeys.revisions(id),
    queryFn: () =>
      unwrap(
        api.GET('/api/v1/synced-blocks/{block_id}/revisions', {
          params: { path: { block_id: id } },
        }),
      ),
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
}

// The page's own edits reach the server through its room, apart from this request: a
// block just written may not be there yet when it is asked for.
const MISSING_RETRY_MS = 800

function makeSyncedBlock({ pageId, anchorId, replaceIds }: SyncedBlockMaking) {
  return unwrap(
    api.POST('/api/v1/pages/{page_id}/synced-blocks', {
      params: { path: { page_id: pageId } },
      body: { anchor_id: anchorId ?? null, replace_ids: replaceIds ?? [] },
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
        if (!(isApiError(error, 409) && error.code === 'synced_block.blocks_missing')) throw error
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
