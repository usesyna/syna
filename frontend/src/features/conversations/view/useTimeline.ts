import { useQuery, useQueryClient } from '@tanstack/react-query'
import type { QueryClient } from '@tanstack/react-query'
import { useCallback, useRef, useState } from 'react'
import { conversationKeys, fetchMessages, fetchThread } from '../api'
import { appendNewer, fromPage, mergeLatest, prependOlder, threadFrom } from '../timeline'
import type { ThreadState, Timeline } from '../timeline'

/** Loads the newest messages, or merges them into what is already loaded after a gap. */
export function loadTimeline(queryClient: QueryClient, conversationId: string) {
  return async (): Promise<Timeline> => {
    const page = await fetchMessages(conversationId)
    const current = queryClient.getQueryData<Timeline>(conversationKeys.timeline(conversationId))
    return current ? mergeLatest(current, page) : fromPage(page)
  }
}

/** Starts loading a conversation before it is opened, on hover or focus of its link. */
export function prefetchTimeline(queryClient: QueryClient, conversationId: string) {
  void queryClient.prefetchQuery({
    queryKey: conversationKeys.timeline(conversationId),
    queryFn: loadTimeline(queryClient, conversationId),
    staleTime: Infinity,
  })
}

/**
 * The loaded messages of a conversation, kept fresh by events, with older and
 * newer pages on demand and a jump to any message.
 */
export function useTimeline(conversationId: string) {
  const queryClient = useQueryClient()
  const key = conversationKeys.timeline(conversationId)
  const query = useQuery({
    queryKey: key,
    queryFn: loadTimeline(queryClient, conversationId),
    // Events keep it fresh; RESYNC invalidates it after a gap.
    staleTime: Infinity,
    gcTime: 10 * 60_000,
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
      const page = await fetchMessages(conversationId, { before: first.id })
      queryClient.setQueryData<Timeline>(key, (latest) => latest && prependOlder(latest, page))
    } finally {
      busy.current.older = false
      setLoadingOlder(false)
    }
    // The key is derived from the conversation id.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [queryClient, conversationId])

  const loadNewer = useCallback(async () => {
    const current = queryClient.getQueryData<Timeline>(key)
    const last = current?.items.filter((item) => !item.outgoing).at(-1)
    if (!current?.hasNewer || !last || busy.current.newer) return
    busy.current.newer = true
    setLoadingNewer(true)
    try {
      const page = await fetchMessages(conversationId, { after: last.id })
      queryClient.setQueryData<Timeline>(key, (latest) => latest && appendNewer(latest, page))
    } finally {
      busy.current.newer = false
      setLoadingNewer(false)
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [queryClient, conversationId])

  /** Makes sure a message is loaded, with what surrounds it. False when it is out of reach. */
  const loadAround = useCallback(
    async (messageId: string): Promise<boolean> => {
      const current = queryClient.getQueryData<Timeline>(key)
      if (current?.items.some((item) => item.id === messageId)) return true
      try {
        const page = await fetchMessages(conversationId, { around: messageId })
        if (!page.items.some((item) => item.id === messageId)) return false
        queryClient.setQueryData<Timeline>(key, fromPage(page))
        return true
      } catch {
        return false
      }
    },
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [queryClient, conversationId],
  )

  /** Back to the newest messages after reading far back. */
  const loadLatest = useCallback(async () => {
    const page = await fetchMessages(conversationId)
    queryClient.setQueryData<Timeline>(key, (current) => ({
      ...fromPage(page),
      items: [...page.items, ...(current?.items.filter((item) => item.outgoing) ?? [])],
    }))
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [queryClient, conversationId])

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
