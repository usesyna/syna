import { act, renderHook } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import { useAttachments } from './useAttachments'

const { uploadAttachment } = vi.hoisted(() => ({ uploadAttachment: vi.fn() }))

vi.mock('@/features/files/useUploadLimit', () => ({ useUploadLimit: () => 25 * 1024 * 1024 }))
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
  expect(result.current.files[0]).toMatchObject({
    conversationId: 'a',
    attachment: original,
    copies: [
      { conversationId: 'b', attachment: inB },
      { conversationId: 'c', attachment: inC },
    ],
  })
})

it('keeps a readable original after a failed send and restores it without downloading a revoked copy', async () => {
  const original = {
    id: 'upload-a',
    file_name: 'brief.txt',
    content_type: 'text/plain',
    size_bytes: 5,
  }
  const replacement = { ...original, id: 'upload-b' }
  const fetch = vi.fn().mockResolvedValueOnce(new Response('brief'))
  vi.stubGlobal('fetch', fetch)
  uploadAttachment.mockResolvedValueOnce(replacement)

  const first = renderHook(() => useAttachments('a', [original]))
  await act(async () => {
    expect((await first.result.current.prepare('b')).attachments).toEqual([replacement])
  })
  // The send failed after preparing the file; the draft persisted the pending uploads.
  const [pending] = first.result.current.files
  first.unmount()
  const restored = renderHook(() =>
    useAttachments(
      'a',
      [pending!.attachment!],
      { [pending!.attachment!.id]: pending!.conversationId },
      undefined,
      { [pending!.attachment!.id]: pending!.copies },
    ),
  )
  fetch.mockResolvedValue(new Response(null, { status: 404 }))
  expect((await restored.result.current.prepare('a')).attachments).toEqual([original])
  expect(fetch).toHaveBeenCalledExactlyOnceWith('/conversations/a/attachments/upload-a')
})
