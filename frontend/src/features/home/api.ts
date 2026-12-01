import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { api, unwrap } from '@/api/client'
import type { Schemas } from '@/api/client'
import { queryKeys } from '@/api/hooks'
import { askKeys, getConversation } from '@/features/ask/api'
import { hasVerifiedAnswer } from './checklist'

export type SampleStatus = Schemas['SampleWorkspaceStatus']

export const sampleKeys = { status: ['sample-workspace'] as const }

const POLL = 1500

export function homeFeedQuery(userId: string, workspaceId?: string) {
  return {
    queryKey: ['home', userId, workspaceId ?? 'all'],
    staleTime: 15_000,
    queryFn: () =>
      unwrap(api.GET('/api/v1/me/home', { params: { query: { workspace_id: workspaceId } } })),
  }
}

/** Whether to offer the sample company, or how far the one this person asked for is. */
export function useSampleStatus() {
  return useQuery({
    queryKey: sampleKeys.status,
    queryFn: () => unwrap(api.GET('/api/v1/sample-workspace')),
    // The content arrives in a few seconds: follow it until it is ready.
    refetchInterval: (query) => (query.state.data?.sample?.state === 'creating' ? POLL : false),
  })
}

/** Starts the sample company in the language of the interface. */
export function useCreateSample() {
  const queryClient = useQueryClient()
  const { i18n } = useTranslation()
  return useMutation({
    mutationFn: () =>
      unwrap(
        api.POST('/api/v1/sample-workspace', {
          body: { language: i18n.language.startsWith('it') ? 'it' : 'en' },
        }),
      ),
    onSuccess: async (status) => {
      queryClient.setQueryData(sampleKeys.status, status)
      // The workspace exists at once: the switcher and the routes must know about it.
      await queryClient.invalidateQueries({ queryKey: queryKeys.me })
    },
  })
}

/** Deletes the sample workspace with everything in it. Owners only. */
export function useRemoveSample() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (workspaceId: string) =>
      unwrap(
        api.DELETE('/api/v1/workspaces/{workspace_id}/sample', {
          params: { path: { workspace_id: workspaceId } },
        }),
      ),
    onSuccess: async () => {
      await queryClient.invalidateQueries({ queryKey: sampleKeys.status })
      await queryClient.invalidateQueries({ queryKey: queryKeys.me })
    },
  })
}

const ITEM_PAGE = 100
const ITEM_PAGES = 5

/**
 * What the person can read among the indexed items the model may process (no level above
 * `ceiling`; null: no ceiling), looking through the most recent ones: whether there is any
 * item, and whether one of them came from a source. Undefined while the ceiling is not known.
 */
export function useReadableItems(workspaceId: string, ceiling: number | null | undefined) {
  return useQuery({
    enabled: ceiling !== undefined,
    queryKey: ['home', 'readable-items', workspaceId, ceiling ?? null],
    queryFn: async ({ signal }) => {
      let cursor: string | undefined
      let any = false
      for (let page = 0; page < ITEM_PAGES; page += 1) {
        const result = await unwrap(
          api.GET('/api/v1/memory/items', {
            params: { query: { workspace_id: workspaceId, cursor, limit: ITEM_PAGE } },
            signal,
          }),
        )
        const readable = result.items.filter(
          (item) => ceiling == null || item.level_rank <= ceiling,
        )
        any = any || readable.length > 0
        if (readable.some((item) => item.connection_id)) return { any, fromSource: true }
        if (!result.next_cursor) break
        cursor = result.next_cursor
      }
      return { any, fromSource: false }
    },
  })
}

/**
 * Whether the person wrote something in the workspace: a note, a page or a whiteboard is
 * mirrored in the memory with its author. Undefined while unknown or when not asked.
 */
export function useWroteContent(workspaceId: string, userId: string, enabled: boolean) {
  return useQuery({
    enabled: enabled && userId !== '',
    queryKey: ['home', 'wrote-content', workspaceId, userId],
    queryFn: async ({ signal }) => {
      const result = await unwrap(
        api.GET('/api/v1/memory/items', {
          params: { query: { workspace_id: workspaceId, author_user_id: userId, limit: 1 } },
          signal,
        }),
      )
      return result.items.length > 0
    },
  })
}

const SCAN = 10
const HISTORY_PAGE = 100

/**
 * Whether one of the workspace's conversations holds a finished answer with a source the person
 * can read. The history is followed page by page, newest first, a few conversations at a time,
 * until one qualifies or none is left, so an early answer is never missed behind newer questions.
 * A conversation that cannot be opened fails the query unless an answer was found: it may have
 * been the one.
 */
export function useVerifiedAnswer(workspaceId: string) {
  const queryClient = useQueryClient()
  return useQuery({
    queryKey: [...askKeys.conversations, 'verified-answer', workspaceId],
    retry: false,
    queryFn: async ({ signal }) => {
      let unread = false
      for (let offset = 0; ; offset += HISTORY_PAGE) {
        const history = await unwrap(
          api.GET('/api/v1/ask/conversations', {
            params: {
              query: { workspace_id: workspaceId, limit: HISTORY_PAGE, offset },
            },
            signal,
          }),
        )
        for (let start = 0; start < history.items.length; start += SCAN) {
          const chunk = await Promise.allSettled(
            history.items.slice(start, start + SCAN).map((item) =>
              queryClient.fetchQuery({
                queryKey: askKeys.conversation(item.id),
                queryFn: ({ signal }) => getConversation(item.id, signal),
              }),
            ),
          )
          if (chunk.some((read) => read.status === 'fulfilled' && hasVerifiedAnswer(read.value))) {
            return true
          }
          if (chunk.some((read) => read.status === 'rejected')) unread = true
        }
        if (!history.items.length || offset + history.items.length >= history.total) break
      }
      if (unread) throw new Error('A conversation could not be read')
      return false
    },
  })
}
