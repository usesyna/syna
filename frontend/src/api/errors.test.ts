import { describe, expect, it, vi } from 'vitest'
import i18n from '@/i18n'
import { api, ApiError, onUnauthorized, unwrap } from './client'
import { errorKey, errorMessage } from './errors'

function result(status: number, body: unknown, headers: Record<string, string> = {}) {
  return Promise.resolve({
    data: status < 400 ? body : undefined,
    error: status >= 400 ? body : undefined,
    response: new Response(null, { status, headers }),
  })
}

describe('unwrap', () => {
  it('returns the data of a successful response', async () => {
    await expect(unwrap(result(200, { ok: true }))).resolves.toEqual({ ok: true })
  })

  it('throws an ApiError with the detail and Retry-After', async () => {
    const error = await unwrap(
      result(429, { detail: 'Too many failed sign-in attempts' }, { 'Retry-After': '120' }),
    ).catch((caught: unknown) => caught)
    expect(error).toBeInstanceOf(ApiError)
    expect(error).toMatchObject({ status: 429, retryAfter: 120 })
  })

  it('reports an unreachable server as status 0', async () => {
    const error = await unwrap(Promise.reject(new TypeError('fetch failed'))).catch(
      (caught: unknown) => caught,
    )
    expect(error).toMatchObject({ status: 0 })
  })
})

describe('errorMessage', () => {
  const t = i18n.getFixedT('en')

  it('recognises known details', () => {
    expect(errorKey(new ApiError(401, 'Invalid email or password'))).toBe('invalidCredentials')
    expect(errorKey(new ApiError(403, 'Invalid setup token'))).toBe('invalidSetupToken')
  })

  it('falls back on the status code', () => {
    expect(errorKey(new ApiError(404, 'Something new'))).toBe('notFound')
    expect(errorKey(new ApiError(503))).toBe('server')
    expect(errorKey(new Error('boom'))).toBe('unknown')
  })

  it('tells how long to wait when throttled', () => {
    const error = new ApiError(429, 'Too many failed sign-in attempts', 600)
    expect(errorMessage(error, t)).toBe(
      'Too many attempts in a short time. Try again in 10 minutes.',
    )
  })

  it('speaks Italian', () => {
    const it = i18n.getFixedT('it')
    expect(errorMessage(new ApiError(0), it)).toMatch(/non è raggiungibile/)
  })
})

describe('onUnauthorized', () => {
  const unauthorized = () => Promise.resolve(new Response('{}', { status: 401 }))

  it('fires when a session-bound call gets a 401', async () => {
    const listener = vi.fn()
    const unsubscribe = onUnauthorized(listener)
    await api.GET('/api/v1/workspaces', { fetch: unauthorized })
    unsubscribe()
    expect(listener).toHaveBeenCalledOnce()
  })

  it('ignores a wrong password', async () => {
    const listener = vi.fn()
    const unsubscribe = onUnauthorized(listener)
    await api.POST('/api/v1/auth/login', {
      body: { email: 'a@example.com', password: 'x' },
      fetch: unauthorized,
    })
    unsubscribe()
    expect(listener).not.toHaveBeenCalled()
  })
})
