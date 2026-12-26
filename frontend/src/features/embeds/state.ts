import { useCallback, useSyncExternalStore } from 'react'
import type { PageFilter } from '@/features/databases/model/pageFilter'

/*
 * What an embed block has open. The editor may draw a block afresh at any
 * change of the page, which starts its component again: what must survive
 * (the board open over the page, a row in its peek, a view's unsaved filter)
 * lives here, by block id, and the overlays live outside the document.
 */
export interface BlockUi {
  /** The row of a database block open in its peek. */
  rowId: string | null
  /** The view shown, when the person can't save the choice in the page. */
  viewId: string | null
  /** The unsaved filter, sorts and grouping of a database block, encoded. */
  adhoc: string
  search: string
  /** Seen once a view setting changed from the block: its note is not repeated. */
  noted: boolean
  /** What this reader chose in the filter of the page, when it is not what the page keeps. */
  pageFilter: PageFilter | null
}

const EMPTY: BlockUi = {
  rowId: null,
  viewId: null,
  adhoc: '',
  search: '',
  noted: false,
  pageFilter: null,
}
const states = new Map<string, BlockUi>()
const listeners = new Set<() => void>()

function emit() {
  for (const listener of listeners) listener()
}

function subscribe(listener: () => void) {
  listeners.add(listener)
  return () => listeners.delete(listener)
}

export function setBlockUi(blockId: string, change: Partial<BlockUi>): void {
  if (change.rowId) {
    for (const [id, state] of states) {
      if (id !== blockId && state.rowId) states.set(id, { ...state, rowId: null })
    }
  }
  states.set(blockId, { ...(states.get(blockId) ?? EMPTY), ...change })
  emit()
}

export function useBlockUi(blockId: string): [BlockUi, (change: Partial<BlockUi>) => void] {
  const state = useSyncExternalStore(subscribe, () => states.get(blockId) ?? EMPTY)
  const set = useCallback((change: Partial<BlockUi>) => setBlockUi(blockId, change), [blockId])
  return [state, set]
}

// --- The whiteboard open over the page ----------------------------------------

export interface OpenBoard {
  /** The page whose editor opened it: each editor on screen draws only its own. */
  hostId: string
  whiteboardId: string
  /** The block it was opened from: focus goes back to it on close. */
  blockId: string
}

let board: OpenBoard | null = null

export function openBoard(next: OpenBoard | null): void {
  board = next
  emit()
}

export function useOpenBoard(): OpenBoard | null {
  return useSyncExternalStore(subscribe, () => board)
}

// --- What the slash menu asked for ---------------------------------------------

export interface EmbedRequest {
  kind: 'newWhiteboard' | 'newDatabase' | 'pickWhiteboard' | 'pickDatabase' | 'newHtml' | 'pickHtml'
  /** The page whose editor asked: each editor on screen answers only its own. */
  hostId: string
  /** The block where the slash menu was opened. */
  anchorId: string
}

let request: EmbedRequest | null = null

export function requestEmbed(next: EmbedRequest | null): void {
  request = next
  emit()
}

export function useEmbedRequest(): EmbedRequest | null {
  return useSyncExternalStore(subscribe, () => request)
}
