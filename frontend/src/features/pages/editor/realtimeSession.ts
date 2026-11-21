import { WebsocketProvider } from 'y-websocket'
import { ySyncPluginKey } from 'y-prosemirror'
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

const writingUpdates = new WeakMap<WebSocket, { proposal: Uint8Array; sent: boolean }>()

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

  override send(data: Parameters<WebSocket['send']>[0]) {
    const writing = writingUpdates.get(this)
    if (writing && data instanceof Uint8Array && data[0] === 0 && data[1] === 2) {
      const header = [4, 2, ...lengthBytes(writing.proposal.length)]
      const message = new Uint8Array(header.length + writing.proposal.length + data.length - 2)
      message.set(header)
      message.set(writing.proposal, header.length)
      message.set(data.subarray(2), header.length + writing.proposal.length)
      super.send(message)
      writing.sent = true
    } else {
      super.send(data)
    }
  }
}

const inserting = new WeakSet<WebSocket>()

/** The server inserts the paragraph after checking its readers. Only a committed edit
 * enters this document and its local undo history. */
export async function sendAnswerInsertion(
  provider: WebsocketProvider,
  proposal: string,
  anchor: string,
  capture: (edit: () => void) => void,
): Promise<'offline' | 'changed' | 'audience' | undefined> {
  const socket = provider.ws
  if (!provider.synced || socket?.readyState !== WebSocket.OPEN) return 'offline'
  if (inserting.has(socket)) return 'changed'
  inserting.add(socket)
  const encoder = new TextEncoder()
  const token = encoder.encode(proposal)
  const id = encoder.encode(anchor)
  return new Promise((resolve) => {
    const closed = () => finish('offline')
    const timeout = setTimeout(() => socket.close(), 10_000)
    function finish(error?: 'offline' | 'changed' | 'audience') {
      clearTimeout(timeout)
      socket!.removeEventListener('close', closed)
      socket!.removeEventListener('answer-result', received)
      inserting.delete(socket!)
      resolve(error)
    }
    function received(event: Event) {
      const data = (event as CustomEvent<Uint8Array>).detail
      if (data[1] !== 1) return finish(data[1] === 2 ? 'audience' : 'changed')
      capture(() => Y.applyUpdate(provider.doc, data.subarray(2), ySyncPluginKey))
      finish()
    }
    socket.addEventListener('close', closed)
    socket.addEventListener('answer-result', received)
    const header = [6, 2, ...lengthBytes(token.length)]
    const size = lengthBytes(id.length)
    const frame = new Uint8Array(header.length + token.length + size.length + id.length)
    frame.set(header)
    frame.set(token, header.length)
    frame.set(size, header.length + token.length)
    frame.set(id, header.length + token.length + size.length)
    socket.send(frame)
  })
}

/** Send one local transaction with its proposal and wait for the server to store it. */
export function sendWritingEdit(
  provider: WebsocketProvider,
  proposal: string,
  edit: () => void,
  revert: () => void,
): Promise<boolean> | null {
  const socket = provider.ws
  if (!provider.synced || socket?.readyState !== WebSocket.OPEN) return null
  const writing = { proposal: new TextEncoder().encode(proposal), sent: false }
  const before = Y.encodeStateVector(provider.doc)
  return new Promise((resolve, reject) => {
    function finish(accepted: boolean) {
      clearTimeout(timeout)
      socket!.removeEventListener('writing-result', result)
      socket!.removeEventListener('close', closed)
      if (!accepted && writing.sent) {
        revert()
        syncRevertedEdit(provider, before)
      }
      resolve(accepted)
    }
    const result = (event: Event) => finish((event as CustomEvent<Uint8Array>).detail[1] === 1)
    const closed = () => finish(false)
    const timeout = setTimeout(closed, 10_000)
    socket.addEventListener('writing-result', result)
    socket.addEventListener('close', closed)
    writingUpdates.set(socket, writing)
    try {
      edit()
      if (!writing.sent) finish(false)
    } catch (cause) {
      reject(cause)
      finish(false)
    } finally {
      writingUpdates.delete(socket)
    }
  })
}

/** Send the reverted state after a rejected edit so later edits have its Yjs clocks. */
function syncRevertedEdit(provider: WebsocketProvider, before: Uint8Array) {
  const socket = provider.ws
  if (socket?.readyState !== WebSocket.OPEN) return
  const update = Y.encodeStateAsUpdate(provider.doc, before)
  const header = [0, 1, ...lengthBytes(update.length)]
  const message = new Uint8Array(header.length + update.length)
  message.set(header)
  message.set(update, header.length)
  socket.send(message)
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
