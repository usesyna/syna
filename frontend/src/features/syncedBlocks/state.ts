import { useCallback, useSyncExternalStore } from 'react'

/*
 * The editor may draw a block afresh at any change of the page, which starts its
 * component again: what must survive (a draft being written, a dialog open) lives
 * here, by block id, outside the document.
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

const EMPTY: SyncedUi = { draft: null, dialog: null }
const states = new Map<string, SyncedUi>()
const listeners = new Set<() => void>()

function emit() {
  for (const listener of listeners) listener()
}

function subscribe(listener: () => void) {
  listeners.add(listener)
  return () => listeners.delete(listener)
}

export function setSyncedUi(blockId: string, change: Partial<SyncedUi>): void {
  states.set(blockId, { ...(states.get(blockId) ?? EMPTY), ...change })
  emit()
}

export function useSyncedUi(blockId: string): [SyncedUi, (change: Partial<SyncedUi>) => void] {
  const state = useSyncExternalStore(subscribe, () => states.get(blockId) ?? EMPTY)
  const set = useCallback((change: Partial<SyncedUi>) => setSyncedUi(blockId, change), [blockId])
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
