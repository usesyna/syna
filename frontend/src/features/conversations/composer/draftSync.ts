import { useEffect } from 'react'
import { api, unwrap } from '@/api/client'
import type { Schemas } from '@/api/client'
import { useMe } from '@/api/hooks'
import { draftKeys, keepDraft, onDraftWritten, readDraft } from './drafts'
import type { Draft } from './drafts'

/*
 * Drafts follow the person to their other devices. This browser stays the first to know: a
 * draft is written here, then sent to the server after a short pause; the drafts of the other
 * devices are fetched when the app opens and when the person comes back to it. The last one
 * written wins. One that was sent or emptied is told to the server as empty, and is not taken
 * back from there until that was heard.
 */

const PUSH_AFTER_MS = 1500
const PULL_EVERY_MS = 15_000
// After what the screen needs first.
const FIRST_PULL_MS = 1200
const EMPTIED_KEY = 'syna.draftsEmptied'

type Remote = Schemas['DraftOut']

function emptied(): Record<string, number> {
  try {
    return JSON.parse(localStorage.getItem(EMPTIED_KEY) ?? '{}') as Record<string, number>
  } catch {
    return {}
  }
}

function rememberEmptied(key: string, at: number | null) {
  const all = emptied()
  if (at === null && !(key in all)) return
  if (at === null) delete all[key]
  else all[key] = at
  try {
    localStorage.setItem(EMPTIED_KEY, JSON.stringify(all))
  } catch {
    // Storage can be unavailable.
  }
}

const mine = (key: string, me: string) =>
  key.startsWith(`account:${me}:`) || key.startsWith(`thread:${me}:`)

async function push(key: string, keepalive = false): Promise<void> {
  const draft = readDraft(key)
  const at = draft?.savedAt ?? emptied()[key]
  if (at === undefined) return
  const content = draft ? { ...draft, savedAt: undefined } : null
  try {
    await unwrap(
      api.PUT('/api/v1/me/drafts', {
        body: { key, content, saved_at: new Date(at).toISOString() },
        keepalive,
      }),
    )
    if (emptied()[key] === at) rememberEmptied(key, null)
  } catch {
    // Kept here; the next pull sends it again.
  }
}

/** Brings this browser and the server to the last draft written of each conversation. */
export function reconcile(me: string, remote: Remote[]): string[] {
  const toPush = new Set<string>()
  const gone = emptied()
  const there = new Map(remote.map((item) => [item.key, item]))
  for (const { key, content, saved_at } of remote) {
    if (!mine(key, me)) continue
    const at = Date.parse(saved_at)
    const here = readDraft(key)?.savedAt ?? gone[key] ?? 0
    if (here > at) toPush.add(key)
    else if (here < at && (content || here))
      keepDraft(key, content ? ({ ...content, savedAt: at } as unknown as Draft) : null)
  }
  for (const key of [...draftKeys(), ...Object.keys(gone)])
    if (mine(key, me) && !there.has(key)) toPush.add(key)
  return [...toPush]
}

export function useDraftSync(): void {
  const me = useMe().data?.user.id
  useEffect(() => {
    if (!me) return
    const waiting = new Map<string, ReturnType<typeof setTimeout>>()
    let stopped = false
    let pulledAt = 0

    const flush = () => {
      for (const [key, timer] of waiting) {
        clearTimeout(timer)
        void push(key, true)
      }
      waiting.clear()
    }
    const pull = async () => {
      if (Date.now() - pulledAt < PULL_EVERY_MS) return
      pulledAt = Date.now()
      const remote = await unwrap(api.GET('/api/v1/me/drafts')).catch(() => null)
      if (!remote || stopped) return
      for (const key of reconcile(me, remote)) if (!waiting.has(key)) void push(key)
    }
    const onVisible = () => {
      if (document.visibilityState === 'visible') void pull()
      else flush()
    }
    const stopListening = onDraftWritten((key, draft) => {
      if (!mine(key, me)) return
      rememberEmptied(key, draft ? null : Date.now())
      clearTimeout(waiting.get(key))
      waiting.set(
        key,
        setTimeout(() => {
          waiting.delete(key)
          void push(key)
        }, PUSH_AFTER_MS),
      )
    })
    const first = setTimeout(() => void pull(), FIRST_PULL_MS)
    window.addEventListener('focus', onVisible)
    window.addEventListener('pagehide', flush)
    document.addEventListener('visibilitychange', onVisible)
    return () => {
      stopped = true
      stopListening()
      clearTimeout(first)
      for (const timer of waiting.values()) clearTimeout(timer)
      window.removeEventListener('focus', onVisible)
      window.removeEventListener('pagehide', flush)
      document.removeEventListener('visibilitychange', onVisible)
    }
  }, [me])
}
