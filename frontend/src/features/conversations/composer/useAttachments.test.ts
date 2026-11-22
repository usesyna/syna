import { act, renderHook } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import { useAttachments } from './useAttachments'

const { uploadAttachment } = vi.hoisted(() => ({ uploadAttachment: vi.fn() }))

vi.mock('../api', () => ({
  uploadAttachment,
  attachmentUrl: (conversationId: string, attachmentId: string) =>
    `/conversations/${conversationId}/attachments/${attachmentId}`,
}))

afterEach(() => {
  vi.unstubAllGlobals()
  vi.resetAllMocks()
})

it('restores attachment ownership and reuploads the same file if sending changes workspace twice', async () => {
  const original = {
    id: 'upload-a',
    file_name: 'brief.txt',
    content_type: 'text/plain',
    size_bytes: 5,
  }
  const inB = { ...original, id: 'upload-b' }
  const inC = { ...original, id: 'upload-c' }
  const fetch = vi.fn(async () => new Response('brief'))
  vi.stubGlobal('fetch', fetch)
  uploadAttachment.mockResolvedValueOnce(inB).mockResolvedValueOnce(inC)

  const { result } = renderHook(() => useAttachments('b', [original], { [original.id]: 'a' }))
  expect(result.current.files[0]?.conversationId).toBe('a')
  const prepare = result.current.prepare
  await act(async () => {
    expect(await prepare('b')).toEqual({ attachments: [inB], previews: {} })
    expect(await prepare('c')).toEqual({ attachments: [inC], previews: {} })
  })
  expect(fetch).toHaveBeenCalledExactlyOnceWith('/conversations/a/attachments/upload-a')
  expect(uploadAttachment.mock.calls.map(([destination]) => destination)).toEqual(['b', 'c'])
  expect(uploadAttachment.mock.calls[0]?.[1]).toBe(uploadAttachment.mock.calls[1]?.[1])
  expect(result.current.files[0]).toMatchObject({ conversationId: 'c', attachment: inC })
})
