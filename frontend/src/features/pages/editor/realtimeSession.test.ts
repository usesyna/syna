import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import * as Y from 'yjs'
import { dropIdleDocuments } from '@/api/documentCache'
import { realtimeSessions } from './realtimeSession'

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
