import { useQuery, useQueryClient } from '@tanstack/react-query'
import type { QueryClient } from '@tanstack/react-query'
import { useCallback, useMemo, useRef, useState } from 'react'
import { api, unwrap } from '@/api/client'
import { snapshotHeader } from '@/api/realtimeSnapshot'
import { conversationKeys, fetchMessages, fetchThread } from '../api'
import {
  appendNewer,
  fromPage,
  latestGap,
  mergeLatest,
  prependOlder,
  threadFrom,
} from '../timeline'
import type { ThreadState, Timeline } from '../timeline'
import { globalKeys, globalThreadQuery } from '../global/api'

async function fetchGlobalMessages(
  conversationId: string,
  anchor: { before?: string; after?: string; around?: string } = {},
  signal?: AbortSignal,
) {
  let realtimeSnapshot: string | undefined
  const page = await unwrap(
    api.GET('/api/v1/global-messages/conversations/{conversation_id}/messages', {
      params: { path: { conversation_id: conversationId }, query: anchor },
      signal,
    }),
    (response) => {
      realtimeSnapshot = response.headers.get(snapshotHeader) ?? undefined
    },
  )
  return realtimeSnapshot
    ? { ...page, items: page.items.map((message) => ({ ...message, realtimeSnapshot })) }
    : page
}

/** Loads the newest messages and fills any gap back to the cached history. */
export function loadTimeline(queryClient: QueryClient, conversationId: string, sourceKey?: string) {
  const key =
    sourceKey === undefined
      ? conversationKeys.timeline(conversationId)
      : globalKeys.timeline(conversationId, sourceKey)
  const sourceIds = sourceKey?.split(',')
  const fetchPage =
    sourceKey === undefined
      ? (anchor: { before?: string }, signal: AbortSignal) =>
          fetchMessages(conversationId, anchor, undefined, signal)
      : (anchor: { before?: string }, signal: AbortSignal) =>
          fetchGlobalMessages(conversationId, anchor, signal)

  return async ({ signal }: { signal: AbortSignal }): Promise<Timeline> => {
    let page = await fetchPage({}, signal)
    while (true) {
      const current = queryClient.getQueryData<Timeline>(key)
      if (!current || current.sourceIds?.join(',') !== sourceKey)
        return sourceIds ? { ...fromPage(page), sourceIds } : fromPage(page)
      const gap = latestGap(current, page)
      if (!gap) return mergeLatest(current, page)

      // A permalink can leave a window far behind the newest page.
      const older = await fetchPage({ before: gap.id }, signal)
      page = { ...page, items: [...older.items, ...page.items], has_older: older.has_older }
    }
  }
}

/** Warm the conversation and its history before the view opens. */
export function prefetchTimeline(queryClient: QueryClient, conversationId: string) {
  void queryClient.fetchQuery(globalThreadQuery(conversationId, { prefetch: true })).then(
    (thread) =>
      queryClient.prefetchQuery(
        timelineQuery(
          queryClient,
          conversationId,
          thread.sources.map((source) => source.conversation_id).join(','),
        ),
      ),
    () => {},
  )
}

function timelineQuery(queryClient: QueryClient, conversationId: string, sourceKey: string) {
  return {
    queryKey: globalKeys.timeline(conversationId, sourceKey),
    queryFn: loadTimeline(queryClient, conversationId, sourceKey),
    staleTime: 60_000,
    gcTime: 10 * 60_000,
  }
}

/** The loaded history, maintained by conversation events, with older and newer pages on demand. */
export function useTimeline(conversationId: string, sourceKey: string) {
  const queryClient = useQueryClient()
  const key = useMemo(
    () => globalKeys.timeline(conversationId, sourceKey),
    [conversationId, sourceKey],
  )
  const sourceIds = useMemo(() => sourceKey.split(','), [sourceKey])
  const query = useQuery({
    ...timelineQuery(queryClient, conversationId, sourceKey),
    refetchOnMount: 'always',
  })
  const [loadingOlder, setLoadingOlder] = useState(false)
  const [loadingNewer, setLoadingNewer] = useState(false)
  const busy = useRef({ older: false, newer: false })

  const loadOlder = useCallback(async () => {
    const current = queryClient.getQueryData<Timeline>(key)
    const first = current?.items.find((item) => !item.outgoing)
    if (!current?.hasOlder || !first || busy.current.older) return
    busy.current.older = true
    setLoadingOlder(true)
    try {
      const page = await fetchGlobalMessages(conversationId, { before: first.id })
      queryClient.setQueryData<Timeline>(key, (latest) => latest && prependOlder(latest, page))
    } finally {
      busy.current.older = false
      setLoadingOlder(false)
    }
  }, [queryClient, conversationId, key])

  const loadNewer = useCallback(async () => {
    const current = queryClient.getQueryData<Timeline>(key)
    const last = current?.items.filter((item) => !item.outgoing).at(-1)
    if (!current?.hasNewer || !last || busy.current.newer) return
    busy.current.newer = true
    setLoadingNewer(true)
    try {
      const page = await fetchGlobalMessages(conversationId, { after: last.id })
      queryClient.setQueryData<Timeline>(key, (latest) => latest && appendNewer(latest, page))
    } finally {
      busy.current.newer = false
      setLoadingNewer(false)
    }
  }, [queryClient, conversationId, key])

  /** Makes sure a message is loaded, with what surrounds it. False when it is out of reach. */
  const loadAround = useCallback(
    async (messageId: string): Promise<boolean> => {
      const current = queryClient.getQueryData<Timeline>(key)
      if (current?.items.some((item) => item.id === messageId)) return true
      try {
        const page = await fetchGlobalMessages(conversationId, { around: messageId })
        if (!page.items.some((item) => item.id === messageId)) return false
        queryClient.setQueryData<Timeline>(key, { ...fromPage(page), sourceIds })
        return true
      } catch {
        return false
      }
    },
    [queryClient, conversationId, key, sourceIds],
  )

  /** Back to the newest messages after reading far back. */
  const loadLatest = useCallback(async () => {
    await queryClient.fetchQuery({
      ...timelineQuery(queryClient, conversationId, sourceKey),
      staleTime: 0,
    })
  }, [queryClient, conversationId, sourceKey])

  return { query, loadOlder, loadNewer, loadAround, loadLatest, loadingOlder, loadingNewer }
}

/** A thread with its replies, kept fresh by events. */
export function useThread(rootId: string | undefined) {
  const queryClient = useQueryClient()
  const query = useQuery({
    queryKey: conversationKeys.thread(rootId ?? ''),
    queryFn: async (): Promise<ThreadState> => {
      const thread = await fetchThread(rootId!)
      const current = queryClient.getQueryData<ThreadState>(conversationKeys.thread(rootId!))
      const outgoing = current?.items.filter((item) => item.outgoing) ?? []
      const state = threadFrom(thread)
      return { ...state, items: [...state.items, ...outgoing] }
    },
    enabled: Boolean(rootId),
    staleTime: Infinity,
  })
  const loadOlder = useCallback(async () => {
    const key = conversationKeys.thread(rootId!)
    const current = queryClient.getQueryData<ThreadState>(key)
    const first = current?.items.find((item) => !item.outgoing)
    if (!current?.hasOlder || !first) return
    const thread = await fetchThread(rootId!, { before: first.id })
    queryClient.setQueryData<ThreadState>(key, (latest) =>
      latest
        ? {
            ...latest,
            ...prependOlder(latest, {
              items: thread.replies,
              has_older: thread.has_older,
              has_newer: latest.hasNewer,
            }),
          }
        : latest,
    )
  }, [queryClient, rootId])
  return { query, loadOlder }
}
