import { useSyncExternalStore } from 'react'
import type { Attachment } from '../api'
import type { AttachmentCopy } from './useAttachments'

/*
 * What someone started writing and did not send, per conversation and per
 * thread, kept in this browser so that it survives a reload.
 */

export interface Draft {
  /** The document of the composer, as BlockNote stores it. */
  blocks: unknown[]
  /** Files already uploaded to the conversation for this message. */
  attachments: Attachment[]
  attachmentOwners?: Record<string, string>
  attachmentCopies?: Record<string, AttachmentCopy[]>
  savedAt: number
}

const PREFIX = 'syna.draft.'
// Drafts nobody came back to are dropped after a month.
const MAX_AGE_MS = 30 * 24 * 3600_000

export function draftKey(conversationId: string, rootId: string | null = null): string {
  return rootId ? `${conversationId}:${rootId}` : conversationId
}

export function mergedDraftKey(me: string, identity: string): string {
  return `thread:${me}:${identity}`
}

export function legacyMergedDraftKey(me: string, participants: string[]): string {
  return `direct:${me}:${[...participants].sort().join(',')}`
}

type Restored = { draft: Draft; source: string }

export function findDraft(key: string, sources: string[]): Restored | null {
  const saved = readDraft(key)
  if (saved) return { draft: saved, source: key }
  let latest: Restored | null = null
  for (const source of sources) {
    const draft = readDraft(source)
    if (draft && (!latest || draft.savedAt > latest.draft.savedAt)) latest = { draft, source }
  }
  return latest
}

export function migrateDraft(key: string, restored: Restored, attachmentOwner: string) {
  if (restored.source === key || readDraft(key)) return
  const { draft, source } = restored
  const attachmentOwners =
    draft.attachmentOwners ??
    Object.fromEntries(draft.attachments.map(({ id }) => [id, attachmentOwner]))
  if (
    writeDraft(key, { ...draft, attachmentOwners }) &&
    readDraft(source)?.savedAt === draft.savedAt
  ) {
    writeDraft(source, null)
  }
}

const listeners = new Set<() => void>()
let version = 0

function changed() {
  version += 1
  for (const listener of listeners) listener()
}

function stored(key: string): string | null {
  try {
    return localStorage.getItem(PREFIX + key)
  } catch {
    return null
  }
}

export function readDraft(key: string): Draft | null {
  try {
    const raw = stored(key)
    if (!raw || raw === 'null') return null
    const draft = JSON.parse(raw) as Draft
    if (Date.now() - draft.savedAt > MAX_AGE_MS) return null
    return draft
  } catch {
    return null
  }
}

export function writeDraft(key: string, draft: Omit<Draft, 'savedAt'> | null): boolean {
  const had = hasDraft(key)
  try {
    if (draft) localStorage.setItem(PREFIX + key, JSON.stringify({ ...draft, savedAt: Date.now() }))
    else localStorage.removeItem(PREFIX + key)
  } catch {
    return false
  }
  if (had !== Boolean(draft)) changed()
  return true
}

export function hasDraft(key: string): boolean {
  const raw = stored(key)
  return raw !== null && raw !== 'null'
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
