import { useSyncExternalStore } from 'react'
import type { Attachment } from '../api'

/*
 * What someone started writing and did not send, per conversation and per
 * thread, kept in this browser so that it survives a reload.
 */

export interface Draft {
  /** The document of the composer, as BlockNote stores it. */
  blocks: unknown[]
  /** Files already uploaded to the conversation for this message. */
  attachments: Attachment[]
  savedAt: number
}

const PREFIX = 'syna.draft.'
// Drafts nobody came back to are dropped after a month.
const MAX_AGE_MS = 30 * 24 * 3600_000

export function draftKey(conversationId: string, rootId: string | null = null): string {
  return rootId ? `${conversationId}:${rootId}` : conversationId
}

const listeners = new Set<() => void>()
let version = 0

function changed() {
  version += 1
  for (const listener of listeners) listener()
}

export function readDraft(key: string): Draft | null {
  try {
    const raw = localStorage.getItem(PREFIX + key)
    if (!raw) return null
    const draft = JSON.parse(raw) as Draft
    if (Date.now() - draft.savedAt > MAX_AGE_MS) return null
    return draft
  } catch {
    return null
  }
}

export function writeDraft(key: string, draft: Omit<Draft, 'savedAt'> | null): void {
  const had = hasDraft(key)
  try {
    if (draft) localStorage.setItem(PREFIX + key, JSON.stringify({ ...draft, savedAt: Date.now() }))
    else localStorage.removeItem(PREFIX + key)
  } catch {
    // storage unavailable: the draft lives as long as the page
  }
  if (had !== Boolean(draft)) changed()
}

export function hasDraft(key: string): boolean {
  try {
    return localStorage.getItem(PREFIX + key) !== null
  } catch {
    return false
  }
}

/** Re-renders when a draft appears or goes; `has(key)` tells whether one is kept. */
export function useDrafts(): { has: (key: string) => boolean } {
  useSyncExternalStore(
    (listener) => {
      listeners.add(listener)
      const onStorage = (event: StorageEvent) => {
        if (event.key?.startsWith(PREFIX)) changed()
      }
      window.addEventListener('storage', onStorage)
      return () => {
        listeners.delete(listener)
        window.removeEventListener('storage', onStorage)
      }
    },
    () => version,
  )
  return { has: hasDraft }
}
