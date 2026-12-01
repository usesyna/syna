import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import type { QueryClient } from '@tanstack/react-query'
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

export type BriefingSummary = Schemas['BriefingSummaryOut']
type SummaryLanguage = 'en' | 'it'

export type SummaryRequest = {
  userId: string
  day: string
  language: SummaryLanguage
  /** What the person snoozed: the server sends none of it to a model, and no sentence cites it. */
  snoozed: readonly string[]
}

function summaryKey({ userId, day, language, snoozed }: SummaryRequest) {
  return ['briefing-summary', userId, day, language, snoozed] as const
}

/** Counts the changes of access: a summary written before the last one is not kept. */
let accessChanges = 0

/**
 * Forgets every summary when access changes: a sentence may name what the person can no
 * longer read, so the next one shown is the server's, filtered anew.
 */
export function forgetBriefingSummaries(client: QueryClient) {
  accessChanges++
  void client.resetQueries({ queryKey: ['briefing-summary'] })
}

/** The language the summary is written in: the interface's. */
export function useSummaryLanguage(): SummaryLanguage {
  const { i18n } = useTranslation()
  return i18n.language.startsWith('it') ? 'it' : 'en'
}

/** Today's summary of the briefing, or whether a model can write it. Never calls a model. */
export function useBriefingSummary(request: SummaryRequest, enabled: boolean) {
  const { language, snoozed } = request
  return useQuery({
    queryKey: summaryKey(request),
    enabled,
    staleTime: 60_000,
    queryFn: ({ signal }) =>
      unwrap(
        api.GET('/api/v1/me/home/briefing/summary', {
          params: { query: { language, snoozed: [...snoozed] } },
          signal,
        }),
      ),
  })
}

/**
 * Writes today's summary, once a day: the server answers with the one written before. The
 * request travels with each call, so a late answer fills its own entry.
 */
export function useWriteBriefingSummary() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: ({ language, snoozed }: SummaryRequest) =>
      unwrap(
        api.POST('/api/v1/me/home/briefing/summary', {
          params: { query: { language, snoozed: [...snoozed] } },
        }),
      ),
    onMutate: () => ({ accessChanges }),
    // A failed attempt keeps nothing: the summary can still be written. One begun before a
    // change of access is read again from the server instead.
    onSuccess: (summary, request, started) => {
      if (summary.state === 'failed') return
      if (started?.accessChanges !== accessChanges)
        void queryClient.invalidateQueries({ queryKey: summaryKey(request) })
      else queryClient.setQueryData(summaryKey(request), summary)
    },
  })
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

/**
 * Whether the person can read an indexed item the model may process (no level above `ceiling`;
 * null: no ceiling). The list is followed to its end unless one qualifies, so recent items above
 * the ceiling never hide an older one below it. Undefined while the ceiling is not known.
 */
export function useReadableItems(workspaceId: string, ceiling: number | null | undefined) {
  return useQuery({
    enabled: ceiling !== undefined,
    queryKey: ['home', 'readable-items', workspaceId, ceiling ?? null],
    queryFn: async ({ signal }) => {
      let cursor: string | undefined
      do {
        const result = await unwrap(
          api.GET('/api/v1/memory/items', {
            params: { query: { workspace_id: workspaceId, cursor, limit: ITEM_PAGE } },
            signal,
          }),
        )
        if (result.items.some((item) => ceiling == null || item.level_rank <= ceiling)) return true
        cursor = result.next_cursor ?? undefined
      } while (cursor)
      return false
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
    queryKey: askKeys.verifiedAnswer(workspaceId),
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
