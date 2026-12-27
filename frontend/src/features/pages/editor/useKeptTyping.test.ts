import { act, renderHook } from '@testing-library/react'
import { expect, it, vi } from 'vitest'
import * as Y from 'yjs'
import { useKeptTyping } from './useKeptTyping'

const { keepText, dropText } = vi.hoisted(() => ({ keepText: vi.fn(), dropText: vi.fn() }))
vi.mock('@/features/app/waiting', () => ({ keepText, dropText }))
vi.mock('@/lib/server', () => ({ inApp: true }))

it('keeps what is written after the copy, also when as much waits as before', async () => {
  vi.useFakeTimers()
  let copies = 0
  keepText.mockImplementation(() => Promise.resolve(`copy ${(copies += 1)}`))
  const doc = new Y.Doc()
  const waiting: Uint8Array[] = []
  doc.on('update', (update: Uint8Array) => waiting.push(update))
  const line = new Y.XmlText()
  doc.getXmlFragment('page').push([line])
  waiting.length = 0
  const connected = () => false
  const updates = { current: waiting }
  const { unmount } = renderHook(() => useKeptTyping('p1', doc, updates, connected))
  line.insert(0, 'one')
  await act(() => vi.advanceTimersByTimeAsync(4000))
  expect(keepText).toHaveBeenCalledTimes(1)
  // The first is stored by the server, and another follows before the next look.
  waiting.length = 0
  line.insert(3, ' two')
  unmount()
  await vi.advanceTimersByTimeAsync(0)
  expect(keepText).toHaveBeenCalledTimes(2)
  expect(keepText.mock.lastCall![1]).toMatchObject({ whole: 'one two' })
  expect(dropText.mock.calls).toEqual([['copy 1'], ['copy 2', false]])
  vi.useRealTimers()
})
