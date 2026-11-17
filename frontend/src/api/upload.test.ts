import { afterEach, describe, expect, it, vi } from 'vitest'
import { ApiError } from './client'
import { isAbort, postForm } from './upload'

class FakeRequest {
  static last: FakeRequest
  upload: { onprogress: ((event: unknown) => void) | null } = { onprogress: null }
  onload: (() => void) | null = null
  onerror: (() => void) | null = null
  onabort: (() => void) | null = null
  onloadend: (() => void) | null = null
  ontimeout: (() => void) | null = null
  status = 0
  responseText = ''
  headers: Record<string, string> = {}
  withCredentials = false
  open = vi.fn()
  setRequestHeader = vi.fn()
  send = vi.fn()
  abort = vi.fn(() => this.onabort?.())
  getResponseHeader = (name: string) => this.headers[name] ?? null
  constructor() {
    FakeRequest.last = this
  }
  answer(status: number, body: unknown) {
    this.status = status
    this.responseText = JSON.stringify(body)
    this.onload?.()
    this.onloadend?.()
  }
}

vi.stubGlobal('XMLHttpRequest', FakeRequest)
afterEach(() => vi.clearAllMocks())

describe('postForm', () => {
  it('sends the form with the session and reports the progress', async () => {
    const onProgress = vi.fn()
    const result = postForm<{ ok: boolean }>('/x', new FormData(), { onProgress })
    const request = FakeRequest.last
    expect(request.open).toHaveBeenCalledWith('POST', '/x')
    expect(request.withCredentials).toBe(true)
    request.upload.onprogress?.({ lengthComputable: true, loaded: 25, total: 100 })
    expect(onProgress).toHaveBeenCalledWith(0.25)
    request.answer(201, { ok: true })
    await expect(result).resolves.toEqual({ ok: true })
  })

  it('throws an ApiError carrying the code and the values of the answer', async () => {
    const result = postForm('/x', new FormData())
    FakeRequest.last.answer(413, {
      detail: 'Too big',
      code: 'attachment.too_large',
      params: { limit_mb: 25 },
    })
    await expect(result).rejects.toMatchObject({
      status: 413,
      code: 'attachment.too_large',
      params: { limit_mb: 25 },
    })
    await result.catch((error: unknown) => expect(error).toBeInstanceOf(ApiError))
  })

  it('rejects with status 0 when the server cannot be reached', async () => {
    const result = postForm('/x', new FormData())
    FakeRequest.last.onerror?.()
    await expect(result).rejects.toMatchObject({ status: 0 })
  })

  it('aborts on signal and says so', async () => {
    const controller = new AbortController()
    const result = postForm('/x', new FormData(), { signal: controller.signal })
    controller.abort()
    const error = await result.catch((caught: unknown) => caught)
    expect(isAbort(error)).toBe(true)
    expect(FakeRequest.last.abort).toHaveBeenCalled()
  })
})
