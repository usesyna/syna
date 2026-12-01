import { WebsocketProvider } from 'y-websocket'
import * as Y from 'yjs'
import { documentCacheGeneration, registerIdleDocument } from '@/api/documentCache'

/** The shared document of one page or whiteboard and its connection to the server. */
export interface RealtimeSession {
  doc: Y.Doc
  provider: WebsocketProvider
  writable: () => boolean
  subscribeWrite: (listener: () => void) => () => void
}

interface Entry {
  session: RealtimeSession
  generation: number
  listeners: Set<() => void>
  users: number
  timer: ReturnType<typeof setTimeout> | null
  unpark?: () => void
}

function lengthBytes(length: number) {
  const bytes: number[] = []
  while (length >= 128) {
    bytes.push((length & 127) | 128)
    length >>>= 7
  }
  return [...bytes, length]
}

// Built when a session starts, from the WebSocket of that moment.
function pageSocket(): typeof WebSocket {
  return class PageSocket extends WebSocket {
    constructor(url: string | URL, protocols?: string | string[]) {
      super(url, protocols)
      this.addEventListener('message', (event: MessageEvent) => {
        if (!(event.data instanceof ArrayBuffer)) return
        const data = new Uint8Array(event.data)
        if (data[0] !== 5 && data[0] !== 7) return
        event.stopImmediatePropagation()
        this.dispatchEvent(
          new CustomEvent(data[0] === 7 ? 'answer-result' : 'writing-result', { detail: data }),
        )
      })
    }
  }
}

const pendingEdits = new WeakSet<WebSocket>()

type EditError = 'offline' | 'changed' | 'audience' | 'published'
type CaptureEdit = (edit: () => void, origin: WebsocketProvider) => void

/** Wait for the committed update before changing the shared document or its undo history. */
function sendPageEdit(
  provider: WebsocketProvider,
  kind: 'writing' | 'answer',
  proposal: string,
  body: Uint8Array,
  capture: CaptureEdit,
): Promise<EditError | undefined> {
  const socket = provider.ws
  if (!provider.synced || socket?.readyState !== WebSocket.OPEN) return Promise.resolve('offline')
  if (pendingEdits.has(socket)) return Promise.resolve('changed')
  pendingEdits.add(socket)
  const reply = kind === 'answer' ? 'answer-result' : 'writing-result'
  const token = new TextEncoder().encode(proposal)
  const header = [kind === 'answer' ? 6 : 4, 2, ...lengthBytes(token.length)]
  const size = lengthBytes(body.length)
  const frame = new Uint8Array(header.length + token.length + size.length + body.length)
  frame.set(header)
  frame.set(token, header.length)
  frame.set(size, header.length + token.length)
  frame.set(body, header.length + token.length + size.length)

  return new Promise((resolve) => {
    const closed = () => finish('offline')
    const timeout = setTimeout(() => socket.close(), 10_000)
    function finish(error?: EditError) {
      clearTimeout(timeout)
      socket!.removeEventListener('close', closed)
      socket!.removeEventListener(reply, received)
      pendingEdits.delete(socket!)
      resolve(error)
    }
    function received(event: Event) {
      const data = (event as CustomEvent<Uint8Array>).detail
      if (data[1] === 2) return finish('audience')
      if (data[1] === 3) return finish('published')
      if (data[1] !== 1) return finish('changed')
      capture(() => Y.applyUpdate(provider.doc, data.subarray(2), provider), provider)
      finish()
    }
    socket.addEventListener('close', closed)
    socket.addEventListener(reply, received)
    try {
      socket.send(frame)
    } catch {
      finish('offline')
    }
  })
}

// How long to wait for the server to answer a request to sync.
const APPLIED_TIMEOUT_MS = 5_000

/**
 * Resolves true once the server has applied every edit this tab sent before the call: it
 * answers a request to sync (step 1) only after the messages that came before it, with step
 * 2. False when it cannot tell (offline, closed, no answer in time).
 */
export function whenApplied(provider: WebsocketProvider): Promise<boolean> {
  const socket = provider.ws
  if (!provider.synced || socket?.readyState !== WebSocket.OPEN) return Promise.resolve(false)
  const vector = Y.encodeStateVector(provider.doc)
  const frame = new Uint8Array([0, 0, ...lengthBytes(vector.length), ...vector])
  return new Promise((resolve) => {
    const timeout = setTimeout(() => finish(false), APPLIED_TIMEOUT_MS)
    const closed = () => finish(false)
    function finish(applied: boolean) {
      clearTimeout(timeout)
      socket!.removeEventListener('close', closed)
      socket!.removeEventListener('message', received)
      resolve(applied)
    }
    function received(event: MessageEvent) {
      if (!(event.data instanceof ArrayBuffer)) return
      const data = new Uint8Array(event.data)
      if (data[0] === 0 && data[1] === 1) finish(true)
    }
    socket.addEventListener('close', closed)
    socket.addEventListener('message', received)
    try {
      socket.send(frame)
    } catch {
      finish(false)
    }
  })
}

export function sendAnswerInsertion(
  provider: WebsocketProvider,
  proposal: string,
  anchor: string,
  capture: CaptureEdit,
) {
  return sendPageEdit(provider, 'answer', proposal, new TextEncoder().encode(anchor), capture)
}

export function sendWritingEdit(
  provider: WebsocketProvider,
  proposal: string,
  update: Uint8Array,
  capture: CaptureEdit,
) {
  return sendPageEdit(provider, 'writing', proposal, update, capture)
}

// A session outlives a quick unmount and mount of its editor (React's strict
// mode, or leaving the page and coming back at once) without reconnecting.
const IDLE_MS = 1000
const WARM_MS = 5 * 60_000
const MAX_WARM_DOCUMENTS = 2

/** The sessions of one realtime endpoint, such as `pages` or `whiteboards`. */
export function realtimeSessions(endpoint: string) {
  const entries = new Map<string, Entry>()
  const parked = new Set<string>()

  function realtimeUrl(): string {
    const protocol = window.location.protocol === 'https:' ? 'wss:' : 'ws:'
    return `${protocol}//${window.location.host}/api/v1/realtime/${endpoint}`
  }

  function createSession(id: string, replace: () => void): RealtimeSession {
    const doc = new Y.Doc()
    // The server is the only peer: other tabs go through it too, so that what
    // "Saved" means is the same everywhere.
    const provider = new WebsocketProvider(realtimeUrl(), id, doc, {
      connect: false,
      disableBc: true,
      params:
        endpoint === 'pages' ? { ack: '1', capability: '1', identity: '1' } : { identity: '1' },
      ...(endpoint === 'pages' ? { WebSocketPolyfill: pageSocket() } : {}),
    })
    let writable = false
    const listeners = new Set<() => void>()
    const setWritable = (value: boolean) => {
      if (writable === value) return
      writable = value
      for (const listener of listeners) listener()
    }
    // Stored-snapshot acknowledgements arrive on every page connection; a sync watcher
    // reads them while it runs, and they are ignored otherwise.
    provider.messageHandlers[4] ??= () => {}
    // Capability frames precede the first sync of each page connection.
    provider.messageHandlers[8] = () => setWritable(false)
    provider.messageHandlers[9] = () => setWritable(true)
    let identity: string | undefined
    provider.messageHandlers[10] = (_encoder, decoder) => {
      const next = new TextDecoder().decode(decoder.arr.subarray(decoder.pos))
      // A replacement connects with an empty document and can accept its first identity.
      // Close this socket before its first sync frame could merge two documents.
      if (identity !== undefined && identity !== next) replace()
      else identity = next
    }
    // A transient disconnect leaves the local editor writable until the server says otherwise.
    provider.on('closed', () => setWritable(false))
    return {
      doc,
      provider,
      writable: () => writable,
      subscribeWrite(listener) {
        listeners.add(listener)
        return () => listeners.delete(listener)
      },
    }
  }

  function entryFor(id: string): Entry {
    let entry = entries.get(id)
    const generation = documentCacheGeneration()
    if (entry?.users === 0 && entry.generation !== generation) {
      discard(id, entry)
      entry = undefined
    }
    if (!entry) {
      const create = () => {
        const session = createSession(id, () => {
          if (created.users === 0) {
            discard(id, created)
            return
          }
          const previous = created.session
          created.session = create()
          previous.provider.destroy()
          previous.doc.destroy()
          created.session.provider.connect()
          for (const listener of created.listeners) listener()
        })
        session.provider.on('status', ({ status }: { status: string }) => {
          if (status === 'disconnected' && created.users === 0 && created.session === session) {
            // Let the provider finish processing the close before disposing it.
            queueMicrotask(() => {
              if (!session.provider.synced && created.session === session) discard(id, created)
            })
          }
        })
        return session
      }
      const created: Entry = {
        session: create(),
        generation,
        listeners: new Set(),
        users: 0,
        timer: null,
      }
      entry = created
      entries.set(id, entry)
      releaseLater(id, entry)
    }
    return entry
  }

  function discard(id: string, entry: Entry) {
    if (entry.users > 0 || entries.get(id) !== entry) return
    entries.delete(id)
    entry.unpark?.()
    if (entry.timer) clearTimeout(entry.timer)
    entry.session.provider.destroy()
    entry.session.doc.destroy()
  }

  function releaseLater(id: string, entry: Entry): void {
    if (entry.timer) clearTimeout(entry.timer)
    const remove = registerIdleDocument(() => discard(id, entry))
    entry.unpark = () => {
      remove()
      parked.delete(id)
      entry.unpark = undefined
    }
    entry.timer = setTimeout(() => {
      if (entry.users > 0 || entries.get(id) !== entry) return
      const { provider } = entry.session
      if (
        !provider.synced ||
        !provider.wsconnected ||
        entry.generation !== documentCacheGeneration()
      ) {
        discard(id, entry)
        return
      }
      // Keep a small number of synchronized documents warm. Stop advertising
      // this editor's presence, while the server can still revoke the socket.
      provider.awareness.setLocalState(null)
      parked.add(id)
      if (parked.size > MAX_WARM_DOCUMENTS) {
        const oldest = parked.values().next().value!
        discard(oldest, entries.get(oldest)!)
      }
      entry.timer = setTimeout(() => discard(id, entry), WARM_MS)
    }, IDLE_MS)
  }

  return {
    /** The current session of a document, created on first use. */
    getSession(id: string): RealtimeSession {
      return entryFor(id).session
    },
    /** Subscribes to replacements and keeps the document connected until released. */
    holdSession(id: string, listener: () => void): () => void {
      const entry = entryFor(id)
      if (entry.timer) clearTimeout(entry.timer)
      entry.timer = null
      const wasParked = parked.has(id)
      entry.unpark?.()
      if (wasParked) entry.session.provider.awareness.setLocalState({})
      entry.listeners.add(listener)
      entry.users += 1
      if (entry.users === 1) entry.session.provider.connect()
      return () => {
        entry.listeners.delete(listener)
        entry.users -= 1
        if (entry.users === 0) releaseLater(id, entry)
      }
    },
  }
}

const pageSessions = realtimeSessions('pages')

/** The current session of a page, created on first use. */
export const getSession = pageSessions.getSession

/** Subscribes to replacements and keeps the page connected until released. */
export const holdSession = pageSessions.holdSession
