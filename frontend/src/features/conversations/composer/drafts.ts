import { useSyncExternalStore } from 'react'
import { legacyDraftAccount } from '@/api/accountHistory'
import type { Attachment } from '../api'
import type { AttachmentCopy } from './useAttachments'

/*
 * What someone started writing and did not send, per conversation and per
 * thread, kept in this browser so that it survives a reload. `draftSync` carries it to the
 * person's other devices.
 */

export interface Draft {
  /** The document of the composer, as BlockNote stores it. */
  blocks: unknown[]
  /** Files already uploaded to the conversation for this message. */
  attachments: Attachment[]
  attachmentOwners?: Record<string, string>
  attachmentCopies?: Record<string, AttachmentCopy[]>
  owner?: string
  /** Where it was being written, to go back to it from the list of drafts. */
  place?: { conversationId: string; rootId: string | null }
  savedAt: number
}

const PREFIX = 'syna.draft.'
// Drafts nobody came back to are dropped after a month.
const MAX_AGE_MS = 30 * 24 * 3600_000

export function draftKey(me: string, conversationId: string, rootId: string | null = null): string {
  return `account:${me}:${legacyDraftKey(conversationId, rootId)}`
}

export function legacyDraftKey(conversationId: string, rootId: string | null = null): string {
  return rootId ? `${conversationId}:${rootId}` : conversationId
}

export function mergedDraftKey(me: string, identity: string): string {
  return `thread:${me}:${identity}`
}

export function legacyMergedDraftKey(me: string, participants: string[]): string {
  return `direct:${me}:${[...participants].sort().join(',')}`
}

export interface MergedDraft {
  key: string
  me: string
  sources: string[]
  legacyKeys: string[]
}

export type Restored = { draft: Draft; source: string }

export function findMergedDraft({ key, me, sources, legacyKeys }: MergedDraft): Restored | null {
  const saved = readDraft(key)
  if (saved) return { draft: saved, source: key }
  const candidates = new Set([...sources.map((source) => draftKey(me, source)), ...legacyKeys])
  // Older group composers could save under the source they opened, even when uploads
  // went to another source. Local file ownership can still identify that draft.
  const threadPrefix = `${PREFIX}thread:${me}:`
  const participantPrefix = `${PREFIX}direct:${me}:`
  try {
    for (const storedKey of Object.keys(localStorage)) {
      const sourceKey =
        storedKey.startsWith(threadPrefix) &&
        /^[0-9a-f-]{36}$/.test(storedKey.slice(threadPrefix.length))
      if (!sourceKey && !storedKey.startsWith(participantPrefix)) continue
      const candidate = storedKey.slice(PREFIX.length)
      if (candidate === key || candidates.has(candidate)) continue
      const draft = readDraft(candidate)
      if (
        draft?.attachments?.length &&
        draft.attachments.every(
          ({ id }) =>
            sources.includes(draft.attachmentOwners?.[id] ?? '') ||
            draft.attachmentCopies?.[id]?.some(({ conversationId }) =>
              sources.includes(conversationId),
            ),
        )
      )
        candidates.add(candidate)
    }
  } catch {
    // Storage can be unavailable.
  }
  return newestDraft(findDraft(key, [...candidates]), findLegacyDraft(me, sources))
}

export function findDraft(key: string, sources: string[]): Restored | null {
  const saved = readDraft(key)
  if (saved) return { draft: saved, source: key }
  let latest: Restored | null = null
  for (const source of sources) {
    const draft = readDraft(source)
    if (draft) latest = newestDraft(latest, { draft, source })
  }
  return latest
}

export function findLegacyDraft(me: string, sources: string[]): Restored | null {
  const account = legacyDraftAccount()
  let latest: Restored | null = null
  for (const source of sources) {
    const draft = readDraft(source)
    if (draft && (draft.owner === undefined ? account === me : draft.owner === me))
      latest = newestDraft(latest, { draft, source })
  }
  return latest
}

function newestDraft(first: Restored | null, second: Restored | null): Restored | null {
  return second && (!first || second.draft.savedAt > first.draft.savedAt) ? second : first
}

export function removeRestoredDraft({ source, draft }: Restored): boolean {
  const current = readDraft(source)
  return JSON.stringify(current) !== JSON.stringify(draft) || writeDraft(source, null)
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
    if (
      !Array.isArray(draft.blocks) ||
      !Array.isArray(draft.attachments) ||
      !Number.isFinite(draft.savedAt) ||
      Date.now() - draft.savedAt > MAX_AGE_MS
    )
      return null
    return draft
  } catch {
    return null
  }
}

export function writeDraft(key: string, draft: Omit<Draft, 'savedAt'> | null): boolean {
  const before = readDraft(key)
  // Opening a conversation writes its draft again: unchanged, it keeps the time it was written.
  if (before && draft && sameContent(before, draft)) return true
  if (!before && !draft) return store(key, null)
  if (!store(key, draft && { ...draft, savedAt: Date.now() })) return false
  for (const listener of writeListeners) listener(key, draft)
  if (Boolean(before) !== Boolean(draft)) changed()
  return true
}

/** Whatever the order of the fields: the server does not keep it. */
function sameContent(before: Draft, draft: Omit<Draft, 'savedAt'>): boolean {
  const flat = (value: unknown) =>
    JSON.stringify(value, (_, item: unknown) =>
      item && typeof item === 'object' && !Array.isArray(item)
        ? Object.fromEntries(Object.entries(item).sort(([a], [b]) => (a < b ? -1 : 1)))
        : item,
    )
  return (
    flat({ ...before, place: undefined }) ===
    flat({ ...draft, place: undefined, savedAt: before.savedAt })
  )
}

function store(key: string, draft: Draft | null): boolean {
  try {
    if (draft) localStorage.setItem(PREFIX + key, JSON.stringify(draft))
    else localStorage.removeItem(PREFIX + key)
    return true
  } catch {
    return false
  }
}

type WriteListener = (key: string, draft: Omit<Draft, 'savedAt'> | null) => void
const writeListeners = new Set<WriteListener>()

/** Hears every draft written or removed by the person in this tab. */
export function onDraftWritten(listener: WriteListener): () => void {
  writeListeners.add(listener)
  return () => writeListeners.delete(listener)
}

type ArrivalListener = (key: string, before: Draft | null, draft: Draft | null) => void
const arrivalListeners = new Set<ArrivalListener>()

/** Hears the drafts that arrive from another device. */
export function onDraftArrived(listener: ArrivalListener): () => void {
  arrivalListeners.add(listener)
  return () => arrivalListeners.delete(listener)
}

/** Keeps the draft of another device as it was written there. */
export function keepDraft(key: string, draft: Draft | null): void {
  const before = readDraft(key)
  if (!store(key, draft)) return
  for (const listener of arrivalListeners) listener(key, before, draft)
  changed()
}

/** The keys of every draft kept in this browser. */
export function draftKeys(): string[] {
  try {
    return Object.keys(localStorage)
      .filter((key) => key.startsWith(PREFIX))
      .map((key) => key.slice(PREFIX.length))
      .filter(hasDraft)
  } catch {
    return []
  }
}

export interface KeptDraft {
  key: string
  draft: Draft
  conversationId: string
  rootId: string | null
}

/** The drafts of the person kept in this browser, the last written first. */
function listDrafts(me: string): KeptDraft[] {
  const account = `account:${me}:`
  return draftKeys()
    .flatMap((key) => {
      const own = key.startsWith(account)
      if (!own && !key.startsWith(`thread:${me}:`)) return []
      const draft = readDraft(key)!
      const [conversationId, rootId = null] = own
        ? key.slice(account.length).split(':')
        : [draft.place?.conversationId, draft.place?.rootId]
      return conversationId ? [{ key, draft, conversationId, rootId }] : []
    })
    .sort((a, b) => b.draft.savedAt - a.draft.savedAt)
}

export function hasDraft(key: string): boolean {
  return readDraft(key) !== null
}

/** Re-renders when a draft appears or goes, and tells which ones are kept. */
export function useDrafts(): {
  has: (key: string) => boolean
  list: (me: string) => KeptDraft[]
} {
  useSyncExternalStore(
    (listener) => {
      listeners.add(listener)
      const onStorage = (event: StorageEvent) => {
        if (event.key === null || event.key.startsWith(PREFIX)) changed()
      }
      window.addEventListener('storage', onStorage)
      return () => {
        listeners.delete(listener)
        window.removeEventListener('storage', onStorage)
      }
    },
    () => version,
  )
  return { has: hasDraft, list: listDrafts }
}
