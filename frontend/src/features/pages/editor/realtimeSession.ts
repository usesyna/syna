import { WebsocketProvider } from 'y-websocket'
import * as Y from 'yjs'

/** The shared document of one page and its connection to the server. */
export interface RealtimeSession {
  doc: Y.Doc
  provider: WebsocketProvider
}

interface Entry {
  session: RealtimeSession
  users: number
  timer: ReturnType<typeof setTimeout> | null
}

// A session outlives a quick unmount and mount of its editor (React's strict
// mode, or leaving the page and coming back at once) without reconnecting.
const IDLE_MS = 1000
const entries = new Map<string, Entry>()

function realtimeUrl(): string {
  const protocol = window.location.protocol === 'https:' ? 'wss:' : 'ws:'
  return `${protocol}//${window.location.host}/api/v1/realtime/pages`
}

function entryFor(pageId: string): Entry {
  let entry = entries.get(pageId)
  if (!entry) {
    const doc = new Y.Doc()
    // The server is the only peer: other tabs go through it too, so that what
    // "Saved" means is the same everywhere.
    const provider = new WebsocketProvider(realtimeUrl(), pageId, doc, {
      connect: false,
      disableBc: true,
    })
    entry = { session: { doc, provider }, users: 0, timer: null }
    entries.set(pageId, entry)
    releaseLater(pageId, entry)
  }
  return entry
}

function releaseLater(pageId: string, entry: Entry): void {
  if (entry.timer) clearTimeout(entry.timer)
  entry.timer = setTimeout(() => {
    if (entry.users > 0 || entries.get(pageId) !== entry) return
    entries.delete(pageId)
    entry.session.provider.destroy()
    entry.session.doc.destroy()
  }, IDLE_MS)
}

/** The session of a page, created on first use. Stable for as long as it is in use. */
export function getSession(pageId: string): RealtimeSession {
  return entryFor(pageId).session
}

/** Keeps the session of a page connected until the returned function is called. */
export function holdSession(pageId: string): () => void {
  const entry = entryFor(pageId)
  if (entry.timer) clearTimeout(entry.timer)
  entry.timer = null
  entry.users += 1
  if (entry.users === 1) entry.session.provider.connect()
  return () => {
    entry.users -= 1
    if (entry.users === 0) releaseLater(pageId, entry)
  }
}
