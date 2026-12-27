import { act, renderHook } from '@testing-library/react'
import { beforeEach, expect, it, vi } from 'vitest'
import { ApiError } from '@/api/client'
import type { WaitingItem } from '@/lib/server'
import {
  closeOld,
  doubtReadable,
  forgetWaiting,
  keepText,
  keepWaiting,
  onWritten,
  retryWaiting,
  sendCapture,
  sendMessage,
  sendWaiting,
  wholeOf,
  useWaiting,
} from './waiting'
import type { Written } from './waiting'

const { phone, files, get, createCapture, postMessage } = vi.hoisted(() => ({
  files: { write: vi.fn(), discard: vi.fn() },
  get: vi.fn(),
  phone: { waiting: vi.fn(), read: vi.fn(), forget: vi.fn(), keep: vi.fn() },
  createCapture: vi.fn(),
  postMessage: vi.fn(),
}))
vi.mock('@/lib/server', async (original) => ({
  ...(await original<typeof import('@/lib/server')>()),
  phone: () => phone,
  handOver: (file: File) => files.write(file) as Promise<string>,
  discard: (names: string[]) => files.discard(names) as Promise<void>,
}))
vi.mock('@/lib/offline', async (original) => ({
  ...(await original<typeof import('@/lib/offline')>()),
  mayKeep: () => true,
}))
vi.mock('@/api/client', async (original) => {
  const client = await original<typeof import('@/api/client')>()
  return { ...client, api: { ...client.api, GET: get }, unwrap: (asked: unknown) => asked }
})
vi.mock('@/features/capture/api', () => ({ createCapture }))
vi.mock('@/features/conversations/api', async (original) => ({
  ...(await original<typeof import('@/features/conversations/api')>()),
  postMessage,
}))

const item = (id: string, files: WaitingItem['files'] = []): WaitingItem => ({
  id,
  at: new Date().toISOString(),
  note: id,
  files,
})
beforeEach(() => void vi.resetAllMocks())

it('sends each thing with its own attempt and then lets go of it', async () => {
  const size = (1 << 20) + 3
  phone.waiting.mockResolvedValue({
    items: [item('one', [{ name: 'a.bin', type: 'image/png', size }]), item('two')],
  })
  phone.read.mockImplementation(({ piece }: { piece: number }) =>
    Promise.resolve({ data: btoa('x'.repeat(piece ? 3 : 1 << 20)) }),
  )
  expect(await sendWaiting(99)).toBe(2)
  expect(phone.waiting).toHaveBeenCalledWith({ maxBytes: 99 })
  const [body, files] = createCapture.mock.calls[0] as [object, File[]]
  expect(body).toMatchObject({ attempt_id: 'one', client: 'share', note: 'one' })
  expect(files[0]).toMatchObject({ name: 'a.bin', type: 'image/png', size })
  expect(phone.forget.mock.calls).toEqual([[{ id: 'one' }], [{ id: 'two' }]])
})

it('keeps everything while the server does not answer', async () => {
  phone.waiting.mockResolvedValue({ items: [item('one'), item('two')] })
  createCapture.mockRejectedValue(new ApiError(0))
  expect(await sendWaiting(1)).toBe(0)
  expect(createCapture).toHaveBeenCalledTimes(1)
  expect(phone.forget).not.toHaveBeenCalled()
})

it('goes past what the server refuses, and asks again only when told to', async () => {
  phone.waiting.mockResolvedValue({ items: [item('one'), item('two')] })
  createCapture.mockRejectedValueOnce(new ApiError(413))
  expect(await sendWaiting(1)).toBe(1)
  expect(phone.forget.mock.calls).toEqual([[{ id: 'two' }]])
  phone.waiting.mockResolvedValue({ items: [item('one')] })
  expect(await sendWaiting(1)).toBe(0)
  expect(await retryWaiting(1)).toBe(1)
})

it('sends once when asked twice at the same time', async () => {
  phone.waiting.mockResolvedValue({ items: [item('one')] })
  const both = [sendWaiting(1), sendWaiting(1)]
  expect(await Promise.all(both)).toEqual([1, 1])
  expect(createCapture).toHaveBeenCalledTimes(1)
})

it('lets go of what is deleted while something else is on its way', async () => {
  phone.waiting.mockResolvedValue({ items: [item('one'), item('two'), item('three')] })
  createCapture.mockImplementationOnce(() => forgetWaiting('two'))
  expect(await sendWaiting(1)).toBe(2)
  expect(createCapture.mock.calls.map(([body]) => (body as { note: string }).note)).toEqual([
    'one',
    'three',
  ])
})

it('does not send what is deleted while its files are read, nor delete what is being sent', async () => {
  const files = [{ name: 'a.bin', type: '', size: 1 }]
  phone.waiting.mockResolvedValue({ items: [item('four', files), item('five')] })
  phone.read.mockImplementationOnce(async () => {
    await forgetWaiting('four')
    return { data: btoa('x') }
  })
  createCapture.mockImplementationOnce(async () => {
    await forgetWaiting('five')
    expect(phone.forget.mock.calls).toEqual([[{ id: 'four' }]])
  })
  expect(await sendWaiting(1)).toBe(1)
  expect(phone.forget.mock.calls).toEqual([[{ id: 'four' }], [{ id: 'five' }]])
})

it('keeps a file with a part missing, says so and goes on', async () => {
  const files = [{ name: 'a.bin', type: '', size: 4 }]
  phone.waiting.mockResolvedValue({
    items: [item('six', files), item('seven', files), item('eight')],
  })
  phone.read.mockResolvedValueOnce({ data: btoa('xyz') }).mockRejectedValueOnce(new Error('key'))
  const { result } = renderHook(() => useWaiting())
  await act(async () => expect(await sendWaiting(1)).toBe(1))
  expect(phone.forget.mock.calls).toEqual([[{ id: 'eight' }]])
  expect(result.current.refused).toMatchObject({
    six: expect.stringContaining('could not be read') as string,
    seven: expect.stringContaining('could not be read') as string,
  })
})

it('stops after a month, and at more than the server takes at once', async () => {
  const day = 86_400_000
  phone.waiting.mockResolvedValue({
    items: [
      { ...item('ios'), at: new Date(Date.now() - 31 * day).toISOString() },
      { ...item('android'), at: Date.now() - 31 * day },
      item(
        'heavy',
        Array(5).fill({ name: 'a.bin', type: '', size: 21 << 20 }) as WaitingItem['files'],
      ),
      { ...item('late'), at: Date.now() - 29 * day },
    ],
  })
  const { result } = renderHook(() => useWaiting())
  await act(async () => expect(await retryWaiting(25 << 20)).toBe(1))
  expect(phone.read).not.toHaveBeenCalled()
  expect(phone.forget.mock.calls).toEqual([[{ id: 'late' }]])
  expect(result.current.refused).toMatchObject({
    ios: expect.stringContaining('30 days') as string,
    android: expect.stringContaining('30 days') as string,
    heavy: expect.stringContaining('100 MB') as string,
  })
})

it('goes on when the phone cannot delete what was sent', async () => {
  phone.waiting.mockResolvedValue({ items: [item('nine'), item('ten')] })
  phone.forget.mockRejectedValueOnce(new Error('disk'))
  expect(await sendWaiting(1)).toBe(2)
})

it('keeps in the list what the phone could not delete', async () => {
  phone.waiting.mockResolvedValue({ items: [item('eleven')] })
  createCapture.mockRejectedValue(new ApiError(0))
  const { result } = renderHook(() => useWaiting())
  await act(async () => expect(await sendWaiting(1)).toBe(0))
  phone.forget.mockRejectedValueOnce(new Error('disk'))
  await act(async () => expect(forgetWaiting('eleven')).rejects.toThrow('disk'))
  expect(result.current.items?.map(({ id }) => id)).toEqual(['eleven'])
})

const place: Written & { kind: 'message' } = {
  kind: 'message',
  conversation: 'c1',
  global: false,
  thread_root_id: null,
  broadcast: false,
  attachment_ids: [],
}
/** A phone that remembers what it is given. */
function remembers(...first: WaitingItem[]) {
  let items = first
  phone.waiting.mockImplementation(() => Promise.resolve({ items }))
  phone.keep.mockImplementation((kept: WaitingItem) => {
    items = [...items, { ...kept, at: kept.at ?? new Date().toISOString(), files: [] }]
    return Promise.resolve()
  })
  phone.forget.mockImplementation(({ id }: { id: string }) => {
    items = items.filter((item) => item.id !== id)
    return Promise.resolve()
  })
  return () => items.map((item) => item.id)
}

it('has a message on the phone before it leaves, and lets go of it once it arrived', async () => {
  const waiting = remembers()
  postMessage.mockImplementationOnce(() => {
    expect(waiting()).toEqual(['m1'])
    return Promise.resolve({ id: 'sent' })
  })
  expect(await sendMessage('m1', 'Hello', place)).toEqual({ id: 'sent' })
  expect(waiting()).toEqual([])
})

it('keeps a message that found no server and sends it later as the same attempt', async () => {
  const waiting = remembers()
  postMessage.mockRejectedValueOnce(new ApiError(0)).mockResolvedValue({ id: 'sent' })
  expect(await sendMessage('m2', 'Hello', place)).toBeNull()
  expect(waiting()).toEqual(['m2'])
  const arrived = vi.fn()
  // It is no capture: nothing to say about the inbox.
  expect(await sendWaiting(1, arrived)).toBe(0)
  const attempts = postMessage.mock.calls.map(
    ([, body]) => (body as { attempt_id: string }).attempt_id,
  )
  expect(attempts).toEqual(['m2', 'm2'])
  expect(arrived).toHaveBeenCalledWith({ id: 'sent' })
  expect(waiting()).toEqual([])
})

it('keeps the text of a message that is refused, and says why', async () => {
  const waiting = remembers()
  const { result } = renderHook(() => useWaiting())
  postMessage.mockRejectedValue(new ApiError(403))
  await act(async () => void (await sendMessage('m3', 'Hello', place)))
  await act(async () => void (await sendWaiting(1)))
  expect(postMessage).toHaveBeenCalledTimes(1)
  expect(waiting()).toEqual(['m3'])
  expect(result.current.items?.[0]?.text).toBe('Hello')
  expect(result.current.refused.m3).toBeTruthy()
  await act(() => forgetWaiting('m3'))
})

it('sends what was written before to the same place first', async () => {
  remembers()
  const begin = vi.fn(() => void sendWaiting(1))
  const stop = onWritten(begin)
  postMessage.mockRejectedValueOnce(new ApiError(0)).mockResolvedValue({ id: 'sent' })
  await sendMessage('m4', 'First', place)
  expect(await sendMessage('m5', 'Second', place)).toBeNull()
  await vi.waitFor(() => expect(postMessage).toHaveBeenCalledTimes(3))
  expect(postMessage.mock.calls.map(([, body]) => (body as { body: string }).body)).toEqual([
    'First',
    'First',
    'Second',
  ])
  stop()
})

it('never sends what was being written in a page', async () => {
  const more = JSON.stringify({ kind: 'page', page_id: 'p1' })
  remembers({ ...item('p'), more }, { ...item('own'), more: '{"kind":"capture"}' })
  expect(await sendWaiting(1)).toBe(1)
  expect(createCapture.mock.calls[0]?.[0]).toMatchObject({ attempt_id: 'own', client: 'web' })
  expect(postMessage).not.toHaveBeenCalled()
})

const pageItem = () => phone.keep.mock.lastCall![0] as { id: string; text: string; more: string }

it('has a capture on the phone before it leaves, also when its form is closed meanwhile', async () => {
  const waiting = remembers()
  createCapture.mockImplementationOnce(() => {
    expect(waiting()).toEqual(['c1'])
    return Promise.reject(new ApiError(0))
  })
  expect(await sendCapture('c1', { note: 'Note' }, [], () => false)).toBe('waits')
  expect(waiting()).toEqual(['c1'])
  // Refused with nobody looking, it stays with the reason; with the form open it goes back there.
  createCapture.mockRejectedValue(new ApiError(413))
  expect(await sendCapture('c2', { note: 'Note' }, [], () => false)).toBe('waits')
  expect(waiting()).toEqual(['c1', 'c2'])
  await expect(sendCapture('c3', { note: 'Note' }, [], () => true)).rejects.toThrow()
  expect(waiting()).toEqual(['c1', 'c2'])
  createCapture.mockResolvedValue({ id: 'saved' })
  expect(await sendCapture('c4', { note: 'Note' }, [], () => true)).toEqual({ id: 'saved' })
  expect(waiting()).toEqual(['c1', 'c2'])
})

it('is kept once the phone has it, also when the list cannot be read', async () => {
  phone.keep.mockResolvedValue(undefined)
  phone.waiting.mockRejectedValue(new Error('busy'))
  await expect(
    keepWaiting({ id: 'k1', note: 'Note' }, { kind: 'capture' }),
  ).resolves.toBeUndefined()
})

it('leaves no file behind when the next one cannot be handed over', async () => {
  files.write.mockResolvedValueOnce('first').mockRejectedValueOnce(new Error('full'))
  const two = [new File(['a'], 'a.txt'), new File(['b'], 'b.txt')]
  await expect(keepWaiting({ id: 'k2' }, { kind: 'capture' }, two)).rejects.toThrow('full')
  expect(phone.keep).not.toHaveBeenCalled()
  expect(files.discard).toHaveBeenCalledWith(['first'])
})

it('shows the paragraph around what was typed only while its page may be read', async () => {
  remembers()
  const { result } = renderHook(() => useWaiting())
  const text = { typed: 'mine', whole: 'Secret of others, mine' }
  await act(async () => void (await keepText('p1', text, false)))
  expect(pageItem().text).toBe('mine')
  expect(result.current.readable).toEqual([])
  // Not reached, nothing is known; reached, it may be shown.
  get.mockRejectedValueOnce(new ApiError(0)).mockResolvedValueOnce({})
  await act(async () => void (await sendWaiting(1)))
  expect(result.current.readable).toEqual([])
  await act(async () => void (await sendWaiting(1)))
  expect(result.current.readable).toEqual(['p1'])
  // Away and back, the page is no longer of this person: only their own words stay.
  act(doubtReadable)
  get.mockRejectedValue(new ApiError(403))
  const at = new Date(result.current.items![0]!.at).getTime()
  await act(async () => void (await sendWaiting(1)))
  expect(result.current.items?.map(({ text, more }) => [text, more])).toEqual([
    ['mine', '{"kind":"page","page_id":"p1"}'],
  ])
  // Their days count from when they were written.
  expect(phone.keep.mock.lastCall![0]).toMatchObject({ text: 'mine', at })
  // Where nothing is surely theirs, nothing stays.
  await act(async () => void (await keepText('p1', { whole: 'Secret' }, false)))
  await act(async () => void (await sendWaiting(1)))
  expect(result.current.items).toHaveLength(1)
})

it('closes what surrounds a typed text when its days end, also without the server', async () => {
  const day = 86_400_000
  const more = JSON.stringify({ kind: 'page', page_id: 'p9', whole: 'Secret of others, mine' })
  const at = Date.now() - 6 * day
  remembers({ ...item('old'), at, text: 'mine', more })
  const { result } = renderHook(() => useWaiting())
  const old = () => result.current.items![0]!
  get.mockResolvedValue({})
  await act(async () => void (await sendWaiting(1)))
  expect(wholeOf(old(), result.current)).toBe('Secret of others, mine')
  const clock = vi.spyOn(Date, 'now').mockReturnValue(Date.now() + 2 * day)
  expect(wholeOf(old(), result.current)).toBeUndefined()
  get.mockClear()
  await act(closeOld)
  expect(get).not.toHaveBeenCalled()
  expect(old()).toMatchObject({ text: 'mine', at, more: '{"kind":"page","page_id":"p9"}' })
  clock.mockRestore()
})
