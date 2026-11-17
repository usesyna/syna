import { afterEach, describe, expect, it, vi } from 'vitest'
import { fetchWithRetry } from './client'

const conflict = () =>
  new Response(JSON.stringify({ code: 'database.conflict', detail: 'Try again' }), {
    status: 409,
    headers: { 'Content-Type': 'application/json' },
  })

function post() {
  return new Request('http://localhost/api/v1/pages', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ title: 'Plan' }),
  })
}

describe('fetchWithRetry', () => {
  afterEach(() => vi.unstubAllGlobals())

  it('sends a write again, once, after a database conflict', async () => {
    const send = vi
      .fn<typeof fetch>()
      .mockResolvedValueOnce(conflict())
      .mockResolvedValueOnce(new Response('{}', { status: 200 }))
    vi.stubGlobal('fetch', send)
    const response = await fetchWithRetry(post())
    expect(response.status).toBe(200)
    expect(send).toHaveBeenCalledTimes(2)
    const resent = send.mock.calls[1]?.[0] as Request
    expect(await resent.text()).toBe('{"title":"Plan"}')
  })

  it('gives the second conflict back instead of looping', async () => {
    const send = vi.fn<typeof fetch>().mockImplementation(() => Promise.resolve(conflict()))
    vi.stubGlobal('fetch', send)
    expect((await fetchWithRetry(post())).status).toBe(409)
    expect(send).toHaveBeenCalledTimes(2)
  })

  it('leaves other conflicts and reads alone', async () => {
    const other = new Response(JSON.stringify({ code: 'page.conflict' }), { status: 409 })
    const send = vi.fn<typeof fetch>().mockResolvedValue(other)
    vi.stubGlobal('fetch', send)
    expect((await fetchWithRetry(post())).status).toBe(409)
    expect(send).toHaveBeenCalledTimes(1)
    send.mockClear()
    send.mockResolvedValue(conflict())
    await fetchWithRetry(new Request('http://localhost/api/v1/pages'))
    expect(send).toHaveBeenCalledTimes(1)
  })
})
