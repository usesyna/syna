/**
 * What the editor knows about its connection to the page, and the status it
 * shows near the title. Kept free of Yjs so it can be tested on its own.
 */
export interface SyncSnapshot {
  connection: 'connecting' | 'connected' | 'disconnected'
  /** The document matches the server's since the last (re)connection. */
  synced: boolean
  /** It synchronized at least once since the page was opened. */
  everSynced: boolean
  /**
   * The server ended the session for good: signed out, no access any more, a
   * change or a document over the size limit, or too many messages.
   */
  closed: ClosedReason | null
  /** What the server said when it closed the session. */
  closeReason?: string
  /** When this person last changed the document, in milliseconds. */
  lastLocalChange: number | null
  /** Local changes that have yet to reach the server or be acknowledged. */
  unsent: boolean
}

export type ClosedReason = 'unauthenticated' | 'forbidden' | 'snapshot' | 'tooLarge' | 'rateLimited'

/** The close codes after which reconnecting cannot help (backend pages/realtime.py). */
export const CLOSE_CODES: Record<number, ClosedReason> = {
  4401: 'unauthenticated',
  4403: 'forbidden',
  4409: 'snapshot',
  4413: 'tooLarge',
  4429: 'rateLimited',
}

export type SyncStatus =
  | { kind: 'loading' }
  | { kind: 'saving' }
  | { kind: 'saved' }
  | { kind: 'offline'; unsent: boolean }
  | { kind: 'unauthenticated'; unsent: boolean }
  | { kind: 'forbidden'; unsent: boolean }
  | { kind: 'snapshot'; unsent: boolean }
  | { kind: 'tooLarge'; unsent: boolean; reason?: string }
  | { kind: 'rateLimited'; unsent: boolean }

/**
 * The server stores a page two seconds after the last change it received:
 * changes this recent are still on their way to the database.
 */
export const SETTLE_MS = 2500

export const initialSnapshot: SyncSnapshot = {
  connection: 'connecting',
  synced: false,
  everSynced: false,
  closed: null,
  lastLocalChange: null,
  unsent: false,
}

export function syncStatus(snapshot: SyncSnapshot, now: number): SyncStatus {
  const { connection, synced, everSynced, closed, lastLocalChange, unsent } = snapshot
  if (closed === 'tooLarge') return { kind: closed, unsent, reason: snapshot.closeReason }
  if (closed) return { kind: closed, unsent }
  if (!everSynced) {
    return connection === 'disconnected' ? { kind: 'offline', unsent } : { kind: 'loading' }
  }
  if (connection !== 'connected' || !synced) return { kind: 'offline', unsent }
  if (unsent || (lastLocalChange !== null && now - lastLocalChange < SETTLE_MS)) {
    return { kind: 'saving' }
  }
  return { kind: 'saved' }
}

/** Leaving now could lose something this person typed. */
export function hasPendingWork(status: SyncStatus): boolean {
  return status.kind === 'saving' || ('unsent' in status && status.unsent)
}

/** The server ended the session: nothing more is saved until it reconnects. */
export function isStopped(status: SyncStatus): boolean {
  return (
    status.kind === 'unauthenticated' ||
    status.kind === 'forbidden' ||
    status.kind === 'snapshot' ||
    status.kind === 'tooLarge' ||
    status.kind === 'rateLimited'
  )
}
