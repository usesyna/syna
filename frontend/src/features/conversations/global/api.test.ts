import { afterEach, expect, it, vi } from 'vitest'
import { postGlobalMessage, withGlobalAttachments } from './api'

afterEach(() => vi.unstubAllGlobals())

it('refreshes and retries an attachment send when the server rejects a stale destination', async () => {
  let target = 'acme'
  const submitted: unknown[] = []
  vi.stubGlobal('fetch', async (request: Request) => {
    if (request.method === 'GET') {
      return Response.json({ target: { id: target }, needs_destination: false, writable: true })
    }
    const body = await request.json()
    submitted.push(body)
    if (target === 'acme') {
      target = 'studio'
      return Response.json({ code: 'conversation.write_target_changed' }, { status: 409 })
    }
    return Response.json({ id: 'sent', conversation_id: target }, { status: 201 })
  })
  const prepare = vi.fn(async (destination: string) => ({
    attachments: [
      {
        id: destination + '-file',
        file_name: 'draft.txt',
        content_type: 'text/plain',
        size_bytes: 5,
      },
    ],
    previews: {},
  }))
  const { result } = await withGlobalAttachments('anchor', prepare, (destination, attachmentIds) =>
    postGlobalMessage('anchor', {
      body: 'keep the draft',
      attachment_ids: attachmentIds,
      attachment_conversation_id: destination,
    }),
  )
  expect(result.conversation_id).toBe('studio')
  expect(prepare.mock.calls).toEqual([['acme'], ['studio']])
  expect(submitted).toEqual(
    ['acme', 'studio'].map((destination) => ({
      body: 'keep the draft',
      attachment_ids: [destination + '-file'],
      attachment_conversation_id: destination,
    })),
  )
})
