import { useSyncExternalStore } from 'react'
import { api, isApiError, unwrap } from '@/api/client'
import { errorMessage } from '@/api/errors'
import { createCapture } from '@/features/capture/api'
import type { Capture } from '@/features/capture/api'
import { sizeOf, totalLimit } from '@/features/capture/draft'
import i18n from '@/i18n'
import { postMessage } from '@/features/conversations/api'
import type { Message } from '@/features/conversations/api'
import { postGlobalMessage } from '@/features/conversations/global/api'
import { framed } from '@/lib/frame'
import { newAttempt } from '@/lib/attempt'
import { isAway, mayKeep, roundNow } from '@/lib/offline'
import { discard, handOver, phone } from '@/lib/server'
import type { KeptItem, WaitingItem } from '@/lib/server'

/*
 * What was shared to Syna from other apps, and what was written here and did not leave, waits on
 * the phone, encrypted, until the app sends it. The item is its own attempt: sent twice, the
 * server keeps it once. What was being written in a page waits too, to be read and copied: it is
 * never sent, as the page may have changed since.
 */

/** What an item is, when it was not shared from another app: its `more`, in JSON. */
export type Written =
  | { kind: 'capture' }
  | {
      kind: 'message'
      conversation: string
      /** The messages with a person across workspaces: the server chooses where it goes. */
      global: boolean
      thread_root_id: string | null
      broadcast: boolean
      attachment_ids: string[]
    }
  | {
      kind: 'page'
      page_id: string
      /**
       * What the page had around it too, which may be of others: closed until the server says that
       * the page may still be read, and deleted when it says no. The item's own text is only what
       * this person typed.
       */
      whole?: string
    }

export function writtenOf(item: WaitingItem): Written | null {
  return item.more ? (JSON.parse(item.more) as Written) : null
}

// How much of a file comes from the native side at once: Waiting.piece in mobile/.
const PIECE = 1 << 20

// After this it is no longer sent: the server remembers what it took for twice as long
// (RECEIPT_TTL of syna.capture.service), so nothing arrives twice.
const DAYS = 30
// What may be of others is kept no longer than what was read: Offline in mobile/.
const WHOLE_DAYS = 7

interface State {
  /** Null until the phone was asked. */
  items: WaitingItem[] | null
  /** Why the server did not take one of them, by its id: it would say the same again. */
  refused: Record<string, string>
  /** The one on its way to the server: it can no longer be taken back. */
  sending: string | null
  /** The pages the server let be read since it was last away. */
  readable: string[]
}

interface Shared {
  state: State
  listeners: Set<() => void>
  /** Deleted by the person, also from a round of sending that had already begun. */
  unwanted: Set<string>
  /** On their way straight from where they were written: a round leaves them alone. */
  direct: Set<string>
  /** What was written in the pages that are open: still in them. */
  live: Set<string>
  round: Promise<number> | null
  /** Begins a round, where the person is signed in: AppPhone. */
  begin: (() => void) | null
}

// Both halves of the window look at the same queue.
const host = (framed ? window.parent : window) as unknown as { synaWaiting?: Shared }
const shared = (host.synaWaiting ??= {
  state: { items: null, refused: {}, sending: null, readable: [] },
  listeners: new Set(),
  unwanted: new Set(),
  direct: new Set(),
  live: new Set(),
  round: null,
  begin: null,
})
const { listeners, unwanted, direct } = shared

function set(change: Partial<State>) {
  shared.state = { ...shared.state, ...change }
  for (const listener of listeners) listener()
}

export function useWaiting(): State {
  return useSyncExternalStore(
    (listener) => {
      listeners.add(listener)
      return () => listeners.delete(listener)
    },
    () => shared.state,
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

type Arrived = (message: Message) => void

/**
 * Sends what waits for this server, one at a time, and says how many reached the captures.
 * `arrived` hears of the messages.
 */
export function sendWaiting(maxBytes: number, arrived?: Arrived): Promise<number> {
  shared.round ??= send(maxBytes, arrived).finally(() => {
    shared.round = null
  })
  return shared.round
}

/** How many the server did not take. */
export const refusals = () => Object.keys(shared.state.refused).length

/** Asks the phone what waits. */
async function look(maxBytes?: number): Promise<WaitingItem[]> {
  const items = (await phone().waiting({ maxBytes })).items.filter(
    (item) => !unwanted.has(item.id) && !direct.has(item.id),
  )
  set({ items })
  return items
}

const refuse = (item: { id: string }, why: string) =>
  set({ refused: { ...shared.state.refused, [item.id]: why } })

function deliver(id: string, body: string, to: Written & { kind: 'message' }): Promise<Message> {
  const { conversation, global, thread_root_id, broadcast, attachment_ids } = to
  const rest = { thread_root_id, broadcast, attachment_ids }
  return (global ? postGlobalMessage : postMessage)(conversation, { body, attempt_id: id, ...rest })
}

async function send(maxBytes: number, arrived?: Arrived): Promise<number> {
  await look(maxBytes)
  await closeOld()
  const items = shared.state.items ?? []
  let sent = 0
  for (const item of items) {
    if (shared.state.refused[item.id] || unwanted.has(item.id)) continue
    const written = writtenOf(item)
    if (written?.kind === 'page') {
      await confirmWhole(item, written)
      continue
    }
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
      if (written?.kind === 'message') {
        const message = await deliver(item.id, text ?? '', written)
        arrived?.(message)
      } else {
        const client = written ? 'web' : 'share'
        await createCapture({ url, title, text, note, client, attempt_id: item.id }, files)
        sent += 1
      }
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

/** Asks whether the page may still be read: without it only what is the person's own stays. */
async function confirmWhole(item: WaitingItem, written: Written & { kind: 'page' }): Promise<void> {
  const { page_id, whole } = written
  if (whole === undefined || shared.live.has(item.id)) return
  if (shared.state.readable.includes(page_id)) return
  const round = roundNow()
  try {
    await unwrap(api.GET('/api/v1/pages/{page_id}', { params: { path: { page_id } } }))
    // What was kept answers too, and says nothing of today.
    if (isAway()) return
    // What may be read changed meanwhile.
    if (round !== roundNow()) return await confirmWhole(item, written)
    set({ readable: [...shared.state.readable, page_id] })
  } catch (error) {
    if ([403, 404, 410].some((status) => isApiError(error, status))) await onlyOwn(item, page_id)
  }
}

const isOld = (item: WaitingItem) => daysOf(item) > WHOLE_DAYS

/** What the page had around a typed text, while it may be shown. */
export function wholeOf(item: WaitingItem, { readable }: State): string | undefined {
  const written = writtenOf(item)
  if (written?.kind !== 'page' || isOld(item)) return undefined
  return readable.includes(written.page_id) ? written.whole : undefined
}

/** Deletes what the pages had around what was typed once its days are over, server or not. */
export async function closeOld(): Promise<void> {
  for (const item of shared.state.items ?? []) {
    const written = writtenOf(item)
    if (written?.kind !== 'page' || written.whole === undefined) continue
    if (isOld(item) && !shared.live.has(item.id)) await onlyOwn(item, written.page_id)
  }
}

/** Of a text written in a page, keeps what is surely of this person alone. */
async function onlyOwn(item: WaitingItem, page_id: string): Promise<void> {
  if (item.text) {
    const own = { id: newAttempt(), text: item.text, at: new Date(item.at).getTime() }
    await store(own, { kind: 'page', page_id })
  }
  await letGo(item.id)
  await look()
}

/** The server is away, or what may be read changed: what was confirmed no longer is. */
export const doubtReadable = () => set({ readable: [] })

async function letGo(id: string): Promise<void> {
  await phone().forget({ id })
  set({ items: shared.state.items?.filter((item) => item.id !== id) ?? null })
}

/** Deletes one that is no longer wanted. Too late for the one that is being sent. */
export async function forgetWaiting(id: string): Promise<void> {
  if (shared.state.sending === id) return
  unwanted.add(id)
  try {
    await letGo(id)
  } catch (error) {
    unwanted.delete(id)
    throw error
  }
}

/** Tries again also what was refused, because the person asks. */
export function retryWaiting(maxBytes: number, arrived?: Arrived): Promise<number> {
  set({ refused: {} })
  return sendWaiting(maxBytes, arrived)
}

async function store(
  item: Omit<KeptItem, 'more' | 'files'>,
  written: Written,
  files: File[] = [],
): Promise<void> {
  const handed: NonNullable<KeptItem['files']> = []
  try {
    for (const file of files)
      handed.push({ file: await handOver(file), name: file.name, type: file.type })
    await phone().keep({ ...item, more: JSON.stringify(written), files: handed })
  } finally {
    // Kept, they are elsewhere and encrypted; if not, nothing is left of them.
    await discard(handed.map(({ file }) => file))
  }
}

/** Keeps on the phone something written here. */
export async function keepWaiting(...what: Parameters<typeof store>): Promise<void> {
  await store(...what)
  // It is kept, whether or not the list can be read now.
  await look().catch(() => {})
}

/**
 * Saves a capture that is on the phone before it leaves, as a message: closing the form does not
 * lose it. `waits` when it stays there. What the server refuses goes back to the form if it is
 * still `open`, and stays on the phone with the reason if not.
 */
export async function sendCapture(
  id: string,
  body: Omit<KeptItem, 'id' | 'more' | 'files'>,
  files: File[],
  open: () => boolean,
): Promise<Capture | null | 'waits'> {
  direct.add(id)
  unwanted.delete(id)
  let kept = false
  try {
    kept = await store({ id, ...body }, { kind: 'capture' }, files).then(
      () => true,
      () => false,
    )
    const capture = await createCapture({ ...body, client: 'web', attempt_id: id }, files)
    if (kept)
      await phone()
        .forget({ id })
        .catch(() => unwanted.add(id))
    return capture
  } catch (error) {
    if (!kept) throw error
    if (unreached(error)) return 'waits'
    if (!open()) {
      if (!mayPass(error)) refuse({ id }, errorMessage(error))
      return 'waits'
    }
    // Changed or sent again from the form, it is another one.
    await phone()
      .forget({ id })
      .catch(() => unwanted.add(id))
    throw error
  } finally {
    direct.delete(id)
    if (kept) await look().catch(() => {})
  }
}

/**
 * Sends a message that is on the phone before it leaves, so that nothing loses it: a network
 * that falls, the app closed meanwhile. Null when it stays there, waiting or refused.
 */
export async function sendMessage(
  id: string,
  body: string,
  to: Written & { kind: 'message' },
): Promise<Message | null> {
  direct.add(id)
  let kept = false
  let behind = false
  try {
    // Those written before it to the same place go first.
    const queued = shared.state.items?.some((item) => {
      const other = writtenOf(item)
      return (
        other?.kind === 'message' &&
        other.conversation === to.conversation &&
        !shared.state.refused[item.id]
      )
    })
    kept = await keepWaiting({ id, text: body }, to).then(
      () => true,
      // A phone that is full: sent all the same.
      () => false,
    )
    behind = kept && queued === true
    if (behind) return null
    const message = await deliver(id, body, to)
    if (kept)
      await phone()
        .forget({ id })
        .catch(() => unwanted.add(id))
    return message
  } catch (error) {
    if (!kept) throw error
    if (!mayPass(error)) refuse({ id }, errorMessage(error))
    return null
  } finally {
    direct.delete(id)
    if (kept) await look().catch(() => {})
    // One written while a round went on is not of that round.
    if (behind) void Promise.resolve(shared.round).finally(() => shared.begin?.())
  }
}

/** Says who begins a round of sending when something new waits. */
export function onWritten(begin: () => void): () => void {
  shared.begin = begin
  return () => {
    if (shared.begin === begin) shared.begin = null
  }
}

/**
 * Keeps on the phone what was written in a page and may not be stored, to be read there and
 * copied. `typed`: what is surely of this person; `whole`: with what was around it. Its name, or
 * null when there is nothing to keep or it may not be.
 */
export async function keepText(
  pageId: string,
  { typed = '', whole }: { typed?: string; whole: string },
  live = true,
): Promise<string | null> {
  if (!mayKeep() || !whole.trim()) return null
  const id = newAttempt()
  if (live) shared.live.add(id)
  const more = whole === typed ? {} : { whole }
  await keepWaiting({ id, text: typed }, { kind: 'page', page_id: pageId, ...more })
  return id
}

/** The page has it: the copy goes. Or, not `stored`, the page is closed and the copy stays. */
export async function dropText(id: string, stored = true): Promise<void> {
  shared.live.delete(id)
  if (stored) return letGo(id)
  set({})
  // Its page can say at once whether all of it may be read.
  shared.begin?.()
}

/** Whether a page that is open still has it. */
export const isLive = (id: string) => shared.live.has(id)

/** Whether a failure is only that the server was not reached: 502 to 504 are of a proxy. */
export const unreached = (error: unknown) =>
  isApiError(error) && [0, 502, 503, 504].includes(error.status) && !error.code
