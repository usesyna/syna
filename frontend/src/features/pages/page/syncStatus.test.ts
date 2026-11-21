import { describe, expect, it } from 'vitest'
import {
  CLOSE_CODES,
  hasPendingWork,
  initialSnapshot,
  isStopped,
  SETTLE_MS,
  syncStatus,
} from './syncStatus'
import type { SyncSnapshot } from './syncStatus'

const live: SyncSnapshot = {
  ...initialSnapshot,
  connection: 'connected',
  synced: true,
  everSynced: true,
}

describe('syncStatus', () => {
  it('is loading until the first sync', () => {
    expect(syncStatus(initialSnapshot, 0).kind).toBe('loading')
    expect(syncStatus({ ...initialSnapshot, connection: 'connected' }, 0).kind).toBe('loading')
  })

  it('is offline when the first connection fails', () => {
    expect(syncStatus({ ...initialSnapshot, connection: 'disconnected' }, 0).kind).toBe('offline')
  })

  it('is saved when nothing changed lately', () => {
    expect(syncStatus(live, 1000).kind).toBe('saved')
    expect(syncStatus({ ...live, lastLocalChange: 0 }, SETTLE_MS).kind).toBe('saved')
  })

  it('is saving right after a change, until the server had time to store it', () => {
    expect(syncStatus({ ...live, lastLocalChange: 1000 }, 1000 + SETTLE_MS - 1).kind).toBe('saving')
  })

  it('keeps changes made offline in view until they are sent', () => {
    const offline = { ...live, connection: 'disconnected' as const, synced: false, unsent: true }
    expect(syncStatus(offline, 0)).toEqual({ kind: 'offline', unsent: true })
    // Reconnected but not synchronized again: still offline.
    expect(syncStatus({ ...offline, connection: 'connected' }, 0).kind).toBe('offline')
    expect(syncStatus({ ...offline, connection: 'connected', synced: true }, 0).kind).toBe('saving')
  })

  it('reports a session that ended or an access that was lost, before anything else', () => {
    expect(syncStatus({ ...live, closed: 'forbidden' }, 0)).toEqual({
      kind: 'forbidden',
      unsent: false,
    })
    expect(syncStatus({ ...live, closed: 'unauthenticated', unsent: true }, 0)).toEqual({
      kind: 'unauthenticated',
      unsent: true,
    })
    expect(
      syncStatus({ ...live, closed: 'tooLarge', closeReason: 'Document too large' }, 0),
    ).toEqual({ kind: 'tooLarge', unsent: false, reason: 'Document too large' })
    expect(isStopped(syncStatus({ ...live, closed: 'rateLimited' }, 0))).toBe(true)
    expect(isStopped(syncStatus(live, 0))).toBe(false)
  })
})

describe('hasPendingWork', () => {
  it('holds while saving or while changes wait to be sent', () => {
    expect(hasPendingWork({ kind: 'saving' })).toBe(true)
    expect(hasPendingWork({ kind: 'offline', unsent: true })).toBe(true)
    expect(hasPendingWork({ kind: 'offline', unsent: false })).toBe(false)
    expect(hasPendingWork({ kind: 'saved' })).toBe(false)
  })
})

it('switches to a read-only snapshot when the room holds a hidden block', () => {
  const stopped = syncStatus({ ...initialSnapshot, closed: CLOSE_CODES[4409]! }, 0)
  expect(stopped.kind).toBe('snapshot')
  expect(isStopped(stopped)).toBe(true)
})
