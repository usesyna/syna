import { useCallback, useSyncExternalStore } from 'react'
import { onSessionCleared } from '@/api/session'

/*
 * The editor may draw a block afresh at any change of the page, which starts its
 * component again: what must survive (a draft being written, a dialog open) lives
 * here, outside the document. It is kept for one place only: the signed-in person, the
 * page, the block of the page and the synced block it shows. A copied page keeps the ids
 * of its blocks, and a block of the page may come to show another synced block: neither
 * finds a draft that was not written there. Another person signed in, or none, drops
 * everything kept, and so does the end of the session, whoever signs in next: a draft
 * belongs to the session it was written in.
 */

export interface Draft {
  title: string
  lines: string
  /** The version of the block the draft started from. */
  baseVersion: number
}

export type Dialog = 'detach' | 'remove' | 'versions' | null

export interface SyncedUi {
  draft: Draft | null
  dialog: Dialog
}

/** Where a synced block is shown, for whom. */
export interface SyncedPlace {
  /** The signed-in person. */
  session: string
  /** The page showing it. */
  hostId: string
  /** The block of the page that shows it. */
  containerId: string
  /** The synced block. */
  blockId: string
}

const EMPTY: SyncedUi = { draft: null, dialog: null }
const states = new Map<string, SyncedUi>()
const listeners = new Set<() => void>()
let session = ''

function emit() {
  for (const listener of listeners) listener()
}

function subscribe(listener: () => void) {
  listeners.add(listener)
  return () => listeners.delete(listener)
}

function keyOf(place: SyncedPlace): string {
  return JSON.stringify([place.session, place.hostId, place.containerId, place.blockId])
}

/** Who is signed in now (empty when nobody is): anything kept for someone else is dropped. */
export function forSession(current: string): void {
  if (current === session) return
  session = current
  if (states.size === 0) return
  states.clear()
  emit()
}

onSessionCleared(() => {
  session = ''
  request = null
  states.clear()
  emit()
})

export function setSyncedUi(place: SyncedPlace, change: Partial<SyncedUi>): void {
  forSession(place.session)
  const key = keyOf(place)
  states.set(key, { ...(states.get(key) ?? EMPTY), ...change })
  emit()
}

export function useSyncedUi(place: SyncedPlace): [SyncedUi, (change: Partial<SyncedUi>) => void] {
  const { session: who, hostId, containerId, blockId } = place
  const state = useSyncExternalStore(subscribe, () =>
    who === session ? (states.get(keyOf(place)) ?? EMPTY) : EMPTY,
  )
  const set = useCallback(
    (change: Partial<SyncedUi>) =>
      setSyncedUi({ session: who, hostId, containerId, blockId }, change),
    [who, hostId, containerId, blockId],
  )
  return [state, set]
}

// --- What the slash menu asked for ---------------------------------------------

export interface SyncedRequest {
  kind: 'pick' | 'create'
  /** The page whose editor asked: each editor on screen answers only its own. */
  hostId: string
  /** The block where the slash menu was opened. */
  anchorId: string
}

let request: SyncedRequest | null = null

export function requestSynced(next: SyncedRequest | null): void {
  request = next
  emit()
}

export function useSyncedRequest(): SyncedRequest | null {
  return useSyncExternalStore(subscribe, () => request)
}
