import { WebsocketProvider } from 'y-websocket'
import * as Y from 'yjs'

/** The shared document of one page or whiteboard and its connection to the server. */
export interface RealtimeSession {
  doc: Y.Doc
  provider: WebsocketProvider
  writable: () => boolean
  subscribeWrite: (listener: () => void) => () => void
}

interface Entry {
  session: RealtimeSession
  users: number
  timer: ReturnType<typeof setTimeout> | null
}

function lengthBytes(length: number) {
  const bytes: number[] = []
  while (length >= 128) {
    bytes.push((length & 127) | 128)
    length >>>= 7
  }
  return [...bytes, length]
}

class PageSocket extends WebSocket {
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

/** The sessions of one realtime endpoint, such as `pages` or `whiteboards`. */
export function realtimeSessions(endpoint: string) {
  const entries = new Map<string, Entry>()

  function realtimeUrl(): string {
    const protocol = window.location.protocol === 'https:' ? 'wss:' : 'ws:'
    return `${protocol}//${window.location.host}/api/v1/realtime/${endpoint}`
  }

  function entryFor(id: string): Entry {
    let entry = entries.get(id)
    if (!entry) {
      const doc = new Y.Doc()
      // The server is the only peer: other tabs go through it too, so that what
      // "Saved" means is the same everywhere.
      const provider = new WebsocketProvider(realtimeUrl(), id, doc, {
        connect: false,
        disableBc: true,
        params: endpoint === 'pages' ? { ack: '1', capability: '1' } : {},
        ...(endpoint === 'pages' ? { WebSocketPolyfill: PageSocket } : {}),
      })
      let writable = false
      const listeners = new Set<() => void>()
      const setWritable = (value: boolean) => {
        if (writable === value) return
        writable = value
        for (const listener of listeners) listener()
      }
      // Capability frames precede the first sync of each page connection.
      provider.messageHandlers[8] = () => setWritable(false)
      provider.messageHandlers[9] = () => setWritable(true)
      provider.on('status', ({ status }: { status: string }) => {
        if (status !== 'connected') setWritable(false)
      })
      entry = {
        session: {
          doc,
          provider,
          writable: () => writable,
          subscribeWrite(listener) {
            listeners.add(listener)
            return () => listeners.delete(listener)
          },
        },
        users: 0,
        timer: null,
      }
      entries.set(id, entry)
      releaseLater(id, entry)
    }
    return entry
  }

  function releaseLater(id: string, entry: Entry): void {
    if (entry.timer) clearTimeout(entry.timer)
    entry.timer = setTimeout(() => {
      if (entry.users > 0 || entries.get(id) !== entry) return
      entries.delete(id)
      entry.session.provider.destroy()
      entry.session.doc.destroy()
    }, IDLE_MS)
  }

  return {
    /** The session of a document, created on first use. Stable for as long as it is in use. */
    getSession(id: string): RealtimeSession {
      return entryFor(id).session
    },
    /** Keeps the session of a document connected until the returned function is called. */
    holdSession(id: string): () => void {
      const entry = entryFor(id)
      if (entry.timer) clearTimeout(entry.timer)
      entry.timer = null
      entry.users += 1
      if (entry.users === 1) entry.session.provider.connect()
      return () => {
        entry.users -= 1
        if (entry.users === 0) releaseLater(id, entry)
      }
    },
  }
}

const pageSessions = realtimeSessions('pages')

/** The session of a page, created on first use. Stable for as long as it is in use. */
export const getSession = pageSessions.getSession

/** Keeps the session of a page connected until the returned function is called. */
export const holdSession = pageSessions.holdSession
