import { expect, it, vi } from 'vitest'
import { WebsocketProvider } from 'y-websocket'
import * as Y from 'yjs'
import { STORED_SNAPSHOT_MESSAGE, watchSync } from './watchSync'

const session = (doc: Y.Doc) =>
  new WebsocketProvider('ws://localhost', 'page', doc, { connect: false, disableBc: true })

function acknowledge(provider: WebsocketProvider, doc: Y.Doc) {
  provider.messageHandlers[STORED_SNAPSHOT_MESSAGE]?.(
    { cpos: 0, cbuf: new Uint8Array(), bufs: [] },
    { arr: Y.encodeSnapshot(Y.snapshot(doc)), pos: 0 },
    provider,
    true,
    STORED_SNAPSHOT_MESSAGE,
  )
}

it.each(['connected', 'disconnected'] as const)(
  'replays unacknowledged updates after a snapshot when the edit was made while %s',
  (connection) => {
    const server = new Y.Doc()
    server.getText('paragraph').insert(0, 'Shared')
    const pending: Uint8Array[] = []
    const original = new Y.Doc()
    const first = session(original)
    Y.applyUpdate(original, Y.encodeStateAsUpdate(server), first)
    const report = vi.fn()
    const watch = watchSync(first, original, report, pending)
    first.emit('status', [{ status: 'connected' }])
    first.synced = true
    if (connection === 'disconnected') first.emit('status', [{ status: connection }])
    // The outgoing editor frame never reaches the server.
    original.getText('paragraph').insert(6, ' draft')
    acknowledge(first, server)
    first.emit('closed', [{ code: 4409, reason: '' }, first])
    expect(report).toHaveBeenLastCalledWith({ kind: 'snapshot', unsent: true })
    watch.stop()
    first.destroy()
    original.destroy()

    server.getText('paragraph').insert(0, 'Latest ')
    const restored = new Y.Doc()
    const second = session(restored)
    const next = watchSync(second, restored, report, pending)
    Y.applyUpdate(restored, Y.encodeStateAsUpdate(server), second)
    expect(restored.getText('paragraph').toString()).toBe('Latest Shared')
    restored.on('update', (update) => Y.applyUpdate(server, update))
    second.emit('status', [{ status: 'connected' }])
    second.synced = true
    expect(server.getText('paragraph').toString()).toBe('Latest Shared draft')
    expect(pending).toHaveLength(1)
    expect(report).toHaveBeenLastCalledWith({ kind: 'saving' })
    acknowledge(second, server)
    expect(pending).toHaveLength(0)
    expect(report).toHaveBeenLastCalledWith({ kind: 'saved' })
    next.stop()
    second.destroy()
    restored.destroy()
    server.destroy()
  },
)

it('requires acknowledgement of a deletion even when the state vector has not changed', () => {
  const server = new Y.Doc()
  server.getText('paragraph').insert(0, 'Shared')
  const pending: Uint8Array[] = []
  const doc = new Y.Doc()
  const provider = session(doc)
  Y.applyUpdate(doc, Y.encodeStateAsUpdate(server), provider)
  const onLocalChangesStored = vi.fn()
  const watch = watchSync(provider, doc, vi.fn(), pending, onLocalChangesStored)

  acknowledge(provider, server)
  expect(onLocalChangesStored).not.toHaveBeenCalled()

  doc.getText('paragraph').delete(1, 1)
  acknowledge(provider, server)
  expect(pending).toHaveLength(1)
  expect(onLocalChangesStored).not.toHaveBeenCalled()
  Y.applyUpdate(server, Y.encodeStateAsUpdate(doc))
  acknowledge(provider, server)
  expect(pending).toHaveLength(0)
  expect(onLocalChangesStored).toHaveBeenCalledTimes(1)
  acknowledge(provider, server)
  expect(onLocalChangesStored).toHaveBeenCalledTimes(1)

  watch.stop()
  provider.destroy()
  doc.destroy()
  server.destroy()
})
