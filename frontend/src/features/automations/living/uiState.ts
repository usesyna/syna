import { useCallback, useSyncExternalStore } from 'react'

/*
 * What a living block's header has open (its menu, a dialog, a refresh on its
 * way). The editor draws the block again whenever the document or the
 * selection changes, which can start its component afresh: the state lives
 * here, by rule, so that a menu stays open while the page moves underneath.
 */
export interface BlockUi {
  menu: 'shape' | 'more' | null
  /** The first write was asked for again once already. */
  healed: boolean
  /** When a refresh was asked, and the update time the block had then ('' when unknown). */
  refresh: { at: number; from: string } | null
  refused: boolean
}

const EMPTY: BlockUi = {
  menu: null,
  healed: false,
  refresh: null,
  refused: false,
}
const states = new Map<string, BlockUi>()
const listeners = new Set<() => void>()

function subscribe(listener: () => void) {
  listeners.add(listener)
  return () => listeners.delete(listener)
}

export function setBlockUi(ruleId: string, change: Partial<BlockUi>): void {
  states.set(ruleId, { ...(states.get(ruleId) ?? EMPTY), ...change })
  for (const listener of listeners) listener()
}

export function useBlockUi(ruleId: string): [BlockUi, (change: Partial<BlockUi>) => void] {
  const state = useSyncExternalStore(subscribe, () => states.get(ruleId) ?? EMPTY)
  const set = useCallback((change: Partial<BlockUi>) => setBlockUi(ruleId, change), [ruleId])
  return [state, set]
}

// --- Dialogs ----------------------------------------------------------------------

export interface BlockDialog {
  kind: 'edit' | 'detach'
  ruleId: string
}

let dialog: BlockDialog | null = null

export function openBlockDialog(next: BlockDialog | null): void {
  dialog = next
  for (const listener of listeners) listener()
}

export function useBlockDialog(): BlockDialog | null {
  return useSyncExternalStore(subscribe, () => dialog)
}
