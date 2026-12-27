import { useSyncExternalStore } from 'react'
import { isApiError } from '@/api/client'
import { errorMessage } from '@/api/errors'
import { createCapture } from '@/features/capture/api'
import { sizeOf, totalLimit } from '@/features/capture/draft'
import i18n from '@/i18n'
import { phone } from '@/lib/server'
import type { WaitingItem } from '@/lib/server'

/*
 * What was shared to Syna from other apps waits on the phone, encrypted, until the app sends
 * it to the inbox. The item is its own attempt: sent twice, the server keeps it once.
 */

// How much of a file comes from the native side at once: Waiting.piece in mobile/.
const PIECE = 1 << 20

// After this it is no longer sent: the server remembers what it took for twice as long
// (RECEIPT_TTL of syna.capture.service), so nothing arrives twice.
const DAYS = 30

interface State {
  /** Null until the phone was asked. */
  items: WaitingItem[] | null
  /** Why the server did not take one of them, by its id: it would say the same again. */
  refused: Record<string, string>
  /** The one on its way to the server: it can no longer be taken back. */
  sending: string | null
}

let state: State = { items: null, refused: {}, sending: null }
// Deleted by the person, also from a round of sending that had already begun.
const unwanted = new Set<string>()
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

/** One file, whole. Throws where a part is missing: the rest would look like the file. */
async function fileOf(item: WaitingItem, index: number): Promise<File> {
  const { name, type, size } = item.files[index]!
  const parts: BlobPart[] = []
  for (let from = 0; from < size; from += PIECE) {
    const { data } = await phone().read({ id: item.id, file: index, piece: from / PIECE })
    const part = Uint8Array.from(atob(data), (letter) => letter.charCodeAt(0))
    if (part.length !== Math.min(PIECE, size - from)) throw new Error('A part is missing')
    parts.push(part)
  }
  return new File(parts, name, { type })
}

const daysOf = (item: WaitingItem) => (Date.now() - new Date(item.at).getTime()) / 86_400_000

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
  set({ items: items.filter((item) => !unwanted.has(item.id)) })
  const refuse = (item: WaitingItem, why: string) =>
    set({ refused: { ...state.refused, [item.id]: why } })
  let sent = 0
  for (const item of items) {
    if (state.refused[item.id] || unwanted.has(item.id)) continue
    if (daysOf(item) > DAYS) {
      refuse(item, i18n.t('youPhone.waiting.expired', { ns: 'settings', count: DAYS }))
      continue
    }
    const total = totalLimit(maxBytes)
    if (sizeOf(item.files) > total) {
      refuse(item, i18n.t('errors.filesTooLarge', { limit: Math.round(total / 2 ** 20) }))
      continue
    }
    const files: File[] = []
    try {
      for (let index = 0; index < item.files.length; index += 1)
        files.push(await fileOf(item, index))
    } catch {
      // This one alone: the others have nothing to do with it.
      if (!unwanted.has(item.id))
        refuse(item, i18n.t('youPhone.waiting.unreadable', { ns: 'settings' }))
      continue
    }
    // Deleted while its files were read.
    if (unwanted.has(item.id)) continue
    set({ sending: item.id })
    try {
      const { url, title, text, note } = item
      await createCapture({ url, title, text, note, client: 'share', attempt_id: item.id }, files)
      sent += 1
      // It arrived: a phone that cannot delete it now does not stop the others.
      await letGo(item.id).catch(() => unwanted.add(item.id))
    } catch (error) {
      if (mayPass(error)) break
      refuse(item, errorMessage(error))
    } finally {
      set({ sending: null })
    }
  }
  return sent
}

async function letGo(id: string): Promise<void> {
  await phone().forget({ id })
  set({ items: state.items?.filter((item) => item.id !== id) ?? null })
}

/** Deletes one that is no longer wanted. Too late for the one that is being sent. */
export async function forgetWaiting(id: string): Promise<void> {
  if (state.sending === id) return
  unwanted.add(id)
  try {
    await letGo(id)
  } catch (error) {
    unwanted.delete(id)
    throw error
  }
}

/** Tries again also what was refused, because the person asks. */
export function retryWaiting(maxBytes: number): Promise<number> {
  set({ refused: {} })
  return sendWaiting(maxBytes)
}
