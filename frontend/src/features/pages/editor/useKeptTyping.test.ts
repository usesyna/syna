import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, renderHook } from '@testing-library/react'
import { createElement } from 'react'
import type { ReactNode } from 'react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import * as Y from 'yjs'
import { pageKeys } from '../api'
import { useKeptTyping } from './useKeptTyping'

const { keepText, dropText, offerWords } = vi.hoisted(() => ({
  keepText: vi.fn(),
  dropText: vi.fn(),
  offerWords: vi.fn(),
}))
vi.mock('@/features/app/closedWords', () => ({ offerWords }))
vi.mock('@/features/app/waiting', () => ({ keepText, dropText }))
vi.mock('@/lib/server', () => ({ inApp: true }))

let client: QueryClient
const wrapper = ({ children }: { children: ReactNode }) =>
  createElement(QueryClientProvider, { client }, children)
beforeEach(() => {
  vi.resetAllMocks()
  client = new QueryClient()
  client.setQueryData(['me'], {})
  client.setQueryData(pageKeys.page('p1'), {})
})
afterEach(() => vi.useRealTimers())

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
  const { unmount } = renderHook(() => useKeptTyping('p1', doc, updates, connected), {
    wrapper,
  })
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
})

it.each([
  ['left by the person', () => {}, false],
  ['closed to them', () => client.removeQueries({ queryKey: pageKeys.page('p1') }), true],
  ['closed with the session', () => client.setQueryData(['me'], null), true],
])(
  'gives the words to copy, where nothing is kept, of a page %s: %s',
  async (_, close, offered) => {
    keepText.mockResolvedValue(null)
    const doc = new Y.Doc()
    const line = new Y.XmlText()
    doc.getXmlFragment('page').push([line])
    line.insert(0, 'Of others ')
    const updates = { current: [] as Uint8Array[] }
    doc.on('update', (update: Uint8Array) => updates.current.push(update))
    const { unmount } = renderHook(() => useKeptTyping('p1', doc, updates, () => false), {
      wrapper,
    })
    window.dispatchEvent(new InputEvent('beforeinput', { data: 'mine', inputType: 'insertText' }))
    line.insert(10, 'mine')
    close()
    unmount()
    await new Promise((resolve) => setTimeout(resolve))
    expect(offerWords.mock.calls).toEqual(offered ? [['mine']] : [])
  },
)
