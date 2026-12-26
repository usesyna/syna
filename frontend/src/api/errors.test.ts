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

  it('throws an ApiError with the code, the detail and the wait', async () => {
    const error = await unwrap(
      result(
        429,
        { detail: 'Too many attempts', code: 'auth.throttled', params: { retry_after: 120 } },
        { 'Retry-After': '90' },
      ),
    ).catch((caught: unknown) => caught)
    expect(error).toBeInstanceOf(ApiError)
    expect(error).toMatchObject({ status: 429, code: 'auth.throttled', retryAfter: 120 })
  })

  it('falls back on the Retry-After header', async () => {
    const error = await unwrap(result(429, { detail: 'Slow down' }, { 'Retry-After': '90' })).catch(
      (caught: unknown) => caught,
    )
    expect(error).toMatchObject({ code: null, retryAfter: 90 })
  })

  it('reports an unreachable server as status 0', async () => {
    const error = await unwrap(Promise.reject(new TypeError('fetch failed'))).catch(
      (caught: unknown) => caught,
    )
    expect(error).toMatchObject({ status: 0 })
  })
})

describe('errorMessage', () => {
  it('says which page keeps two projects apart and what to do', () => {
    const error = (title: string) =>
      new ApiError(409, { code: 'project.merge_too_large', params: { limit: 3000, title } })
    const en = i18n.getFixedT('en')
    expect(errorMessage(error('Handbook'), en)).toMatch(/“Handbook”.*3000.*top level/)
    expect(errorMessage(error(''), en)).toContain('“Untitled”')
  })

  const t = i18n.getFixedT('en')

  it('recognises known codes, whatever the wording', () => {
    expect(errorKey(new ApiError(401, { code: 'auth.invalid_credentials', detail: 'Nope' }))).toBe(
      'invalidCredentials',
    )
    expect(errorKey(new ApiError(409, { code: 'member.last_owner' }))).toBe('lastOwner')
  })

  it('says who can convert a property when the caller cannot read every row', () => {
    const error = new ApiError(403, { code: 'database.conversion_needs_full_access' })
    expect(errorKey(error)).toBe('conversionNeedsFullAccess')
    expect(errorMessage(error, t)).toContain('such as a workspace owner')
  })

  it('explains in Italian when a template part can no longer be left out', async () => {
    await i18n.loadLanguages('it')
    const error = new ApiError(422, {
      code: 'project_template.part',
      detail: 'These parts are not optional in this template',
    })
    expect(errorKey(error)).toBe('projectTemplatePart')
    expect(errorMessage(error, i18n.getFixedT('it'))).toContain('Torna indietro')
  })

  it('explains in Italian why a saved template cannot be saved, updated or offered', async () => {
    await i18n.loadLanguages('it')
    const it = i18n.getFixedT('it')
    const large = new ApiError(409, {
      code: 'project_template.too_large',
      detail: 'This project has more files than a template keeps (200)',
      params: { limit: 200 },
    })
    expect(errorMessage(large, it)).toContain('al massimo 200')
    const gone = new ApiError(409, {
      code: 'project_template.source_gone',
      detail: 'The project this template was saved from is no longer available',
    })
    expect(errorMessage(gone, it)).toContain('non esiste più')
    const refused = new ApiError(403, {
      code: 'project_template.instance_admin',
      detail: 'Only an instance admin offers a template to every workspace',
    })
    expect(errorMessage(refused, it)).toContain("amministratore dell'istanza")
  })

  it('says in the reader language which pages can have a cover', async () => {
    await i18n.loadLanguages('it')
    const error = new ApiError(409, {
      code: 'page.cover_unsupported',
      detail: 'Only a doc page or a database row has a cover',
    })
    expect(errorKey(error)).toBe('pageCoverUnsupported')
    expect(errorMessage(error, t)).toBe('Only documents and database rows can have a cover.')
    expect(errorMessage(error, i18n.getFixedT('it'))).toBe(
      'Solo i documenti e le righe dei database possono avere una copertina.',
    )
  })

  it('shows the detail of an unknown code', () => {
    const error = new ApiError(409, { code: 'thing.new_rule', detail: 'A new rule applies' })
    expect(errorMessage(error, t)).toBe('The server refused this: A new rule applies')
  })

  it('names the upload limit when the server gives it', () => {
    const error = new ApiError(413, { code: 'request.too_large', params: { limit_mb: 25 } })
    expect(errorMessage(error, t)).toBe('This file is too large to upload: the limit is 25 MB.')
    expect(errorMessage(new ApiError(413, { code: 'attachment.too_large' }), t)).toBe(
      'This file is too large to upload.',
    )
  })

  it('falls back on the status code', () => {
    expect(errorKey(new ApiError(404))).toBe('notFound')
    expect(errorKey(new ApiError(503, { code: 'http.service_unavailable', detail: 'Down' }))).toBe(
      'server',
    )
    expect(errorKey(new Error('boom'))).toBe('unknown')
  })

  it('tells the user to retry when a concurrent change makes the server busy', () => {
    const error = new ApiError(503, { code: 'server.busy' })
    expect(errorMessage(error, t)).toBe('Another change is in progress. Try again in a moment.')
    expect(errorMessage(error, i18n.getFixedT('it'))).toBe(
      'È in corso un’altra modifica. Riprova tra poco.',
    )
  })

  it('tells how long to wait when throttled', () => {
    const error = new ApiError(429, { code: 'auth.throttled', retryAfter: 600 })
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
