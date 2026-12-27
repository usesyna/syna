import { useSyncExternalStore } from 'react'
import { isApiError } from '@/api/client'
import { errorMessage } from '@/api/errors'
import { createCapture } from '@/features/capture/api'
import { phone } from '@/lib/server'
import type { WaitingItem } from '@/lib/server'

/*
 * What was shared to Syna from other apps waits on the phone, encrypted, until the app sends
 * it to the inbox. The item is its own attempt: sent twice, the server keeps it once.
 */

// How much of a file comes from the native side at once: Waiting.piece in mobile/.
const PIECE = 1 << 20

interface State {
  /** Null until the phone was asked. */
  items: WaitingItem[] | null
  /** Why the server did not take one of them, by its id: it would say the same again. */
  refused: Record<string, string>
}

let state: State = { items: null, refused: {} }
const listeners = new Set<() => void>()

function set(change: Partial<State>) {
  state = { ...state, ...change }
  for (const listener of listeners) listener()
}

export function useWaiting(): State {
  return useSyncExternalStore(
    (listener) => {
      listeners.add(listener)
      return () => listeners.delete(listener)
    },
    () => state,
  )
}

async function fileOf(item: WaitingItem, index: number): Promise<File> {
  const { name, type, size } = item.files[index]!
  const parts: BlobPart[] = []
  for (let piece = 0; piece * PIECE < size; piece += 1) {
    const { data } = await phone().read({ id: item.id, file: index, piece })
    parts.push(Uint8Array.from(atob(data), (letter) => letter.charCodeAt(0)))
  }
  return new File(parts, name, { type })
}

/** Whether another try may do better: no network, a server that is busy or starting. */
function mayPass(error: unknown): boolean {
  return (
    !isApiError(error) ||
    error.status === 0 ||
    error.status === 401 ||
    error.status === 429 ||
    error.status >= 500 ||
    // Not the thing: the server lets no app in for now.
    error.code === 'app.disabled'
  )
}

let sending: Promise<number> | null = null

/** Sends what waits for this server, one at a time, and says how many arrived. */
export function sendWaiting(maxBytes: number): Promise<number> {
  sending ??= send(maxBytes).finally(() => {
    sending = null
  })
  return sending
}

async function send(maxBytes: number): Promise<number> {
  const { items } = await phone().waiting({ maxBytes })
  set({ items })
  let sent = 0
  for (const item of items) {
    if (state.refused[item.id]) continue
    try {
      const files: File[] = []
      for (let index = 0; index < item.files.length; index += 1)
        files.push(await fileOf(item, index))
      const { url, title, text, note } = item
      await createCapture({ url, title, text, note, client: 'share', attempt_id: item.id }, files)
    } catch (error) {
      if (mayPass(error)) break
      set({ refused: { ...state.refused, [item.id]: errorMessage(error) } })
      continue
    }
    sent += 1
    await forgetWaiting(item.id)
  }
  return sent
}

/** Lets go of one: sent, or no longer wanted. */
export async function forgetWaiting(id: string): Promise<void> {
  await phone().forget({ id })
  set({ items: state.items?.filter((item) => item.id !== id) ?? null })
}

/** Tries again also what was refused, because the person asks. */
export function retryWaiting(maxBytes: number): Promise<number> {
  set({ refused: {} })
  return sendWaiting(maxBytes)
}
