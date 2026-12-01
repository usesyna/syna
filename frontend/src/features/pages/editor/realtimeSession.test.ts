import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import * as Y from 'yjs'
import { dropIdleDocuments } from '@/api/documentCache'
import { realtimeSessions, whenApplied } from './realtimeSession'
import type { WebsocketProvider } from 'y-websocket'

class Socket {
  static OPEN = 1
  static opened: Socket[] = []
  readyState = Socket.OPEN
  onopen: (() => void) | null = null
  onmessage: ((event: { data: ArrayBuffer }) => void) | null = null
  onclose: ((event: { code: number }) => void) | null = null

  constructor(readonly url: string) {
    Socket.opened.push(this)
  }

  send() {}
  close() {}
  addEventListener() {}

  identity(id: string) {
    this.frame(Uint8Array.of(10, ...new TextEncoder().encode(id)))
  }

  sync(text: string) {
    const doc = new Y.Doc()
    doc.getArray('blocks').push([text])
    const update = Y.encodeStateAsUpdate(doc)
    this.frame(Uint8Array.of(0, 1, update.length, ...update))
    doc.destroy()
  }

  frame(bytes: Uint8Array<ArrayBuffer>) {
    this.onmessage?.({ data: bytes.buffer })
  }
}

beforeEach(() => {
  Socket.opened = []
  vi.useFakeTimers()
  vi.stubGlobal('WebSocket', Socket)
})

afterEach(() => {
  dropIdleDocuments()
  vi.useRealTimers()
  vi.unstubAllGlobals()
})

it('replaces the document when reconnecting to a different projection', () => {
  const sessions = realtimeSessions('pages')
  const changed = vi.fn()
  const release = sessions.holdSession('page', changed)
  const first = sessions.getSession('page')
  const initial = Socket.opened[0]!
  initial.onopen?.()
  initial.identity('projection-a')
  initial.sync('Visible block')
  expect(first.doc.getArray('blocks').toArray()).toEqual(['Visible block'])

  initial.onclose?.({ code: 1006 })
  vi.advanceTimersByTime(200)
  const next = Socket.opened[1]!
  next.onopen?.()
  next.identity('projection-b')
  next.sync('Visible block')

  const current = sessions.getSession('page')
  expect(changed).toHaveBeenCalledOnce()
  expect(current.doc).not.toBe(first.doc)
  expect(current.doc.getArray('blocks').toArray()).toEqual([])
  const replacement = Socket.opened[2]!
  replacement.onopen?.()
  replacement.identity('projection-c')
  replacement.sync('Visible block')
  expect(current.doc.getArray('blocks').toArray()).toEqual(['Visible block'])
  release()
  vi.advanceTimersByTime(1000)
})

it('retains the canonical document and its edits across reconnects', () => {
  const sessions = realtimeSessions('pages')
  const changed = vi.fn()
  const release = sessions.holdSession('page', changed)
  const first = sessions.getSession('page')
  const initial = Socket.opened[0]!
  initial.onopen?.()
  initial.identity('shared')
  initial.frame(Uint8Array.of(9))
  initial.onclose?.({ code: 1006 })
  expect(first.writable()).toBe(true)
  first.doc.getArray('blocks').push(['Offline edit'])
  vi.advanceTimersByTime(200)
  const next = Socket.opened[1]!
  next.onopen?.()
  next.identity('shared')
  expect(sessions.getSession('page')).toBe(first)
  expect(first.doc.getArray('blocks').toArray()).toEqual(['Offline edit'])
  expect(changed).not.toHaveBeenCalled()
  next.frame(Uint8Array.of(8))
  expect(first.writable()).toBe(false)
  release()
  vi.advanceTimersByTime(1000)
})

it('keeps a synced document warm without presence and discards it when access changes', () => {
  const sessions = realtimeSessions('pages')
  const release = sessions.holdSession('page', vi.fn())
  const first = sessions.getSession('page')
  Socket.opened[0]!.onopen?.()
  Socket.opened[0]!.sync('Cached text')

  release()
  vi.advanceTimersByTime(1100)
  expect(first.provider.awareness.getLocalState()).toBeNull()
  expect(sessions.getSession('page')).toBe(first)
  expect(first.doc.getArray('blocks').toArray()).toEqual(['Cached text'])

  dropIdleDocuments()
  const replacement = sessions.getSession('page')
  expect(replacement).not.toBe(first)
  expect(replacement.doc.getArray('blocks').toArray()).toEqual([])
  dropIdleDocuments()
})

it('tells when the server has applied the edits sent before, by its answer to a sync request', async () => {
  const socket = new EventTarget() as EventTarget & { readyState: number; send: () => void }
  const sent: Uint8Array[] = []
  socket.readyState = WebSocket.OPEN
  socket.send = (frame?: unknown) => void sent.push(frame as Uint8Array)
  const doc = new Y.Doc()
  const provider = { synced: true, ws: socket, doc } as unknown as WebsocketProvider
  const answer = (...bytes: number[]) =>
    socket.dispatchEvent(new MessageEvent('message', { data: Uint8Array.of(...bytes).buffer }))

  let applied: boolean | undefined
  void whenApplied(provider).then((done) => (applied = done))
  // A request to sync from what this tab holds: step 1 of the sync protocol.
  expect([...sent[0]!.subarray(0, 2)]).toEqual([0, 0])
  answer(0, 2, 0) // an edit of someone else
  answer(1, 0) // awareness
  await Promise.resolve()
  expect(applied).toBeUndefined()
  answer(0, 1, 0) // step 2: everything sent before was applied
  await vi.waitFor(() => expect(applied).toBe(true))

  expect(await whenApplied({ ...provider, synced: false } as WebsocketProvider)).toBe(false)
  doc.destroy()
})
