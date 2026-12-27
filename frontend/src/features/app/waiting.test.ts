import { beforeEach, expect, it, vi } from 'vitest'
import { ApiError } from '@/api/client'
import type { WaitingItem } from '@/lib/server'
import { retryWaiting, sendWaiting } from './waiting'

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
  at: '2026-12-27T10:00:00Z',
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
