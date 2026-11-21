import { expect, it, vi } from 'vitest'
import { WebsocketProvider } from 'y-websocket'
import * as Y from 'yjs'
import { watchSync } from './watchSync'

it('replays offline updates into the newly authorized document after a snapshot', () => {
  const server = new Y.Doc()
  server.getText('paragraph').insert(0, 'Shared')
  const pending: Uint8Array[] = []
  const original = new Y.Doc()
  const session = (doc: Y.Doc) =>
    new WebsocketProvider('ws://localhost', 'page', doc, { connect: false, disableBc: true })
  const first = session(original)
  Y.applyUpdate(original, Y.encodeStateAsUpdate(server), first)
  const report = vi.fn()
  const watch = watchSync(first, original, report, pending)
  first.emit('status', [{ status: 'disconnected' }])
  original.getText('paragraph').insert(6, ' offline')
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
  expect(server.getText('paragraph').toString()).toBe('Latest Shared offline')
  expect(pending).toHaveLength(0)
  next.stop()
  second.destroy()
  restored.destroy()
  server.destroy()
})
