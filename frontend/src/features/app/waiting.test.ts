import { act, renderHook } from '@testing-library/react'
import { beforeEach, expect, it, vi } from 'vitest'
import { ApiError } from '@/api/client'
import type { WaitingItem } from '@/lib/server'
import { forgetWaiting, retryWaiting, sendWaiting, useWaiting } from './waiting'

const { phone, createCapture } = vi.hoisted(() => ({
  phone: { waiting: vi.fn(), read: vi.fn(), forget: vi.fn() },
  createCapture: vi.fn(),
}))
vi.mock('@/lib/server', async (original) => ({
  ...(await original<typeof import('@/lib/server')>()),
  phone: () => phone,
}))
vi.mock('@/features/capture/api', () => ({ createCapture }))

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
