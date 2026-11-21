import { WebsocketProvider } from 'y-websocket'
import * as Y from 'yjs'

/** The shared document of one page or whiteboard and its connection to the server. */
export interface RealtimeSession {
  doc: Y.Doc
  provider: WebsocketProvider
}

interface Entry {
  session: RealtimeSession
  users: number
  timer: ReturnType<typeof setTimeout> | null
}

const writingSockets = new WeakSet<WebSocket>()

class PageSocket extends WebSocket {
  override send(data: Parameters<WebSocket['send']>[0]) {
    if (writingSockets.has(this) && data instanceof Uint8Array && data[0] === 0 && data[1] === 2) {
      // Keep the Yjs update payload and use the page protocol's writing message type.
      const message = data.slice()
      message[0] = 4
      super.send(message)
    } else {
      super.send(data)
    }
  }
}

/** Tag the update from one local transaction so the server can keep its attributed version. */
export function sendWritingEdit(provider: WebsocketProvider, edit: () => void): boolean {
  const socket = provider.ws
  if (!provider.synced || socket?.readyState !== WebSocket.OPEN) return false
  writingSockets.add(socket)
  try {
    edit()
  } finally {
    writingSockets.delete(socket)
  }
  return true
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
        params: endpoint === 'pages' ? { ack: '1' } : undefined,
        ...(endpoint === 'pages' ? { WebSocketPolyfill: PageSocket } : {}),
      })
      entry = { session: { doc, provider }, users: 0, timer: null }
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
