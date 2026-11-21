import type { WebsocketProvider } from 'y-websocket'
import * as Y from 'yjs'
import { CLOSE_CODES, initialSnapshot, SETTLE_MS, syncStatus } from './syncStatus'
import type { SyncSnapshot, SyncStatus } from './syncStatus'

export interface SyncWatch {
  /** Try the connection again, for example after signing in in another tab. */
  reconnect: () => void
  stop: () => void
}

/**
 * Follows the connection of a shared document and reports what to show about
 * it: connecting, saving, saved, offline, or why the server ended the session.
 */
export function watchSync(
  provider: WebsocketProvider,
  doc: Y.Doc,
  onStatus: (status: SyncStatus) => void,
  offlineUpdates?: Uint8Array[],
): SyncWatch {
  const snapshot: SyncSnapshot = {
    ...initialSnapshot,
    unsent: Boolean(offlineUpdates?.length),
    connection: provider.wsconnected ? 'connected' : 'connecting',
    synced: provider.synced,
    everSynced: provider.synced,
  }
  let timer: ReturnType<typeof setTimeout> | null = null
  const report = () => {
    onStatus(syncStatus(snapshot, Date.now()))
    if (timer) clearTimeout(timer)
    // Report again once the latest change had time to be stored.
    if (snapshot.lastLocalChange !== null) {
      const left = snapshot.lastLocalChange + SETTLE_MS - Date.now()
      if (left > 0) timer = setTimeout(report, left + 50)
    }
  }
  const onConnection = ({ status }: { status: SyncSnapshot['connection'] }) => {
    snapshot.connection = status
    if (status !== 'connected') snapshot.synced = false
    report()
  }
  const onSync = (synced: boolean) => {
    snapshot.synced = synced
    if (synced) {
      snapshot.everSynced = true
      snapshot.closed = null
      if (offlineUpdates?.length) {
        // Sync has supplied the server document. Reapplying local Yjs updates
        // also works when a snapshot outlived the previous editor session.
        Y.applyUpdate(doc, Y.mergeUpdates(offlineUpdates))
        offlineUpdates.length = 0
      }
      if (snapshot.unsent) {
        // What was done offline has just been sent: the server stores it shortly.
        snapshot.unsent = false
        snapshot.lastLocalChange = Date.now()
      }
    }
    report()
  }
  const onClosed = ({ code, reason }: { code: number; reason: string }) => {
    const closed = CLOSE_CODES[code]
    if (closed) {
      snapshot.closed = closed
      snapshot.closeReason = reason
    }
    report()
  }
  const onUpdate = (update: Uint8Array, origin: unknown) => {
    // Updates coming from the server are not this person's work.
    if (origin === provider) return
    snapshot.lastLocalChange = Date.now()
    if (snapshot.connection !== 'connected' || !snapshot.synced) {
      snapshot.unsent = true
      offlineUpdates?.push(update)
    }
    report()
  }

  provider.on('status', onConnection)
  provider.on('sync', onSync)
  provider.on('closed', onClosed)
  doc.on('update', onUpdate)
  if (provider.synced) onSync(true)
  else report()

  return {
    reconnect: () => {
      snapshot.closed = null
      report()
      provider.connect()
    },
    stop: () => {
      if (timer) clearTimeout(timer)
      provider.off('status', onConnection)
      provider.off('sync', onSync)
      provider.off('closed', onClosed)
      doc.off('update', onUpdate)
    },
  }
}
