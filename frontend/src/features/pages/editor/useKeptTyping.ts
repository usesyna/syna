import { useQueryClient } from '@tanstack/react-query'
import type { QueryClient } from '@tanstack/react-query'
import { useEffect } from 'react'
import type { RefObject } from 'react'
import type * as Y from 'yjs'
import { isApiError } from '@/api/client'
import { queryKeys } from '@/api/hooks'
import { offerWords } from '@/features/app/closedWords'
import { dropText, keepText } from '@/features/app/waiting'
import { isExpired } from '@/lib/offline'
import { inApp } from '@/lib/server'
import { pageKeys } from '../api'
import { typedText, watchTyping } from './typedText'
import type { Typed } from './typedText'

// Between one copy and the next while one types.
const PAUSE_MS = 2000

/** Whether the page closes by itself: access that is gone, a session that ended, or its days. */
function isTaken(client: QueryClient, pageId: string): boolean {
  if (isExpired() || !client.getQueryData(queryKeys.me)) return true
  const { data, error } = client.getQueryState(pageKeys.page(pageId)) ?? {}
  return data === undefined || [403, 404, 410].some((status) => isApiError(error, status))
}

/**
 * In the app, what was written and the server did not store yet is copied on the phone, for when
 * the app is closed before it could be: as soon as the connection falls or the app is left. The
 * document itself brings it back when the app was not closed, and the copy goes. Where it may not
 * be copied there, and the page closes by itself, the person is given their words to copy.
 */
export function useKeptTyping(
  pageId: string,
  doc: Y.Doc,
  updates: RefObject<Uint8Array[]> | undefined,
  connected: () => boolean,
) {
  const queryClient = useQueryClient()
  useEffect(() => {
    if (!inApp || !updates) return
    const typed: Typed = []
    const unwatch = watchTyping(doc, typed)
    let kept: { id: string; of: Uint8Array[] } | null = null
    let last: Promise<unknown> = Promise.resolve()
    const look = (leaving: boolean) => {
      last = last
        .then(async () => {
          const of = [...updates.current]
          // As many as before may be others: one was stored and another was written.
          const same = kept?.of.length === of.length && of.every((one, at) => one === kept?.of[at])
          if (!of.length) {
            if (kept) await dropText(kept.id)
            kept = null
          } else if (!same && (leaving || !connected())) {
            const before = kept
            const id = await keepText(pageId, typedText(doc, of, typed))
            if (id) kept = { id, of }
            if (id && before) await dropText(before.id)
          }
        })
        .catch(() => {})
    }
    // At once: the document goes with the page.
    const taken = () => {
      const left = updates.current.length
      const closed = left > 0 && isTaken(queryClient, pageId)
      return { left, words: closed ? typedText(doc, updates.current, typed).typed : '' }
    }
    const leave = () => look(document.visibilityState !== 'visible')
    const timer = setInterval(() => look(false), PAUSE_MS)
    const fallen = () => look(true)
    document.addEventListener('visibilitychange', leave)
    window.addEventListener('offline', fallen)
    return () => {
      clearInterval(timer)
      unwatch()
      document.removeEventListener('visibilitychange', leave)
      window.removeEventListener('offline', fallen)
      // The page is left with something unsent: it stays readable from the page itself.
      const { left, words } = taken()
      look(true)
      void last.then(() => {
        if (words.trim() && kept?.of.length !== left) offerWords(words)
        if (kept) return dropText(kept.id, false)
      })
    }
  }, [pageId, doc, updates, connected, queryClient])
}
