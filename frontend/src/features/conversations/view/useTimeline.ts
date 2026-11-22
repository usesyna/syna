import { useQuery, useQueryClient } from '@tanstack/react-query'
import type { QueryClient } from '@tanstack/react-query'
import { useCallback, useMemo, useRef, useState } from 'react'
import { conversationKeys, fetchThread } from '../api'
import { appendNewer, fromPage, mergeLatest, prependOlder, threadFrom } from '../timeline'
import type { ThreadState, Timeline } from '../timeline'
import { fetchGlobalMessages, globalKeys, globalThreadQuery } from '../global/api'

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
  const queryKey = globalKeys.timeline(conversationId, sourceKey)
  const sourceIds = sourceKey.split(',')
  return {
    queryKey,
    queryFn: async (): Promise<Timeline> => {
      const page = await fetchGlobalMessages(conversationId)
      const current = queryClient.getQueryData<Timeline>(queryKey)
      if (current?.sourceIds?.join(',') !== sourceKey) return { ...fromPage(page), sourceIds }
      return mergeLatest(current, page)
    },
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
    const page = await fetchGlobalMessages(conversationId)
    queryClient.setQueryData<Timeline>(key, (current) => ({
      ...current,
      ...fromPage(page),
      sourceIds,
      items: [...page.items, ...(current?.items.filter((item) => item.outgoing) ?? [])],
    }))
  }, [queryClient, conversationId, key, sourceIds])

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
