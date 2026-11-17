import { useSyncExternalStore } from 'react'

/*
 * The dialogs of conversations open from the sidebar, the palette and the
 * conversation itself; ConversationsRuntime draws the one that is open.
 */

export type DialogKind = 'channel' | 'direct' | 'browse' | 'status' | 'switch'

interface State {
  kind: DialogKind | null
  /** For a new channel: the project to start in. */
  projectId?: string
}

let state: State = { kind: null }
const listeners = new Set<() => void>()

function set(next: State) {
  state = next
  for (const listener of listeners) listener()
}

export function openDialog(kind: DialogKind, options: Omit<State, 'kind'> = {}) {
  set({ kind, ...options })
}

export function closeDialog() {
  set({ kind: null })
}

export function useConversationDialogs() {
  const current = useSyncExternalStore(
    (listener) => {
      listeners.add(listener)
      return () => listeners.delete(listener)
    },
    () => state,
  )
  return { current, open: openDialog, close: closeDialog }
}
