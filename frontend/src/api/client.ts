import i18next from 'i18next'
import createClient from 'openapi-fetch'
import type { components, paths } from './schema'

export type Schemas = components['schemas']

/**
 * Sends a request, and once more when the database aborted a write the server could not
 * redo (409 `database.conflict`): that is a collision, not an answer, so the person never
 * sees it unless the second try fails too. Reads and uploads are never copied.
 */
export async function fetchWithRetry(request: Request): Promise<Response> {
  // The server writes some names itself, such as the one that stands for a deleted account.
  if (i18next.resolvedLanguage) request.headers.set('Accept-Language', i18next.resolvedLanguage)
  const method = request.method.toUpperCase()
  const type = request.headers.get('Content-Type') ?? ''
  const again =
    method !== 'GET' && method !== 'HEAD' && (!request.body || type.includes('application/json'))
      ? request.clone()
      : null
  const response = await globalThis.fetch(request)
  if (!again || response.status !== 409) return response
  const body: unknown = await response
    .clone()
    .json()
    .catch(() => null)
  if (errorBody(body).code !== 'database.conflict') return response
  await new Promise((resolve) => setTimeout(resolve, 150))
  return globalThis.fetch(again)
}

export const api = createClient<paths>({
  // Same origin: the dev server and the production proxy both serve /api.
  baseUrl: window.location.origin,
  credentials: 'include',
  fetch: fetchWithRetry,
})

/** A failed API call. `status` is 0 when the server could not be reached. */
export class ApiError extends Error {
  readonly status: number
  /** The stable code of the error, such as `member.last_owner`, to match known cases on. */
  readonly code: string | null
  /** The English sentence of the response, shown when the code is not known here. */
  readonly detail: string | null
  /** The values the error is about, such as `retry_after`. */
  readonly params: Record<string, unknown>
  /** Seconds to wait before retrying, from `params.retry_after` or the Retry-After header. */
  readonly retryAfter: number | null

  constructor(
    status: number,
    {
      code = null,
      detail = null,
      params = {},
      retryAfter = null,
    }: {
      code?: string | null
      detail?: string | null
      params?: Record<string, unknown>
      retryAfter?: number | null
    } = {},
  ) {
    super(detail ?? `Request failed with status ${status}`)
    this.name = 'ApiError'
    this.status = status
    this.code = code
    this.detail = detail
    this.params = params
    this.retryAfter = retryAfter
  }
}

/** The body of every error response: `{ detail, code, params }`. */
function errorBody(body: unknown): {
  code: string | null
  detail: string | null
  params: Record<string, unknown>
} {
  const value = body && typeof body === 'object' ? (body as Record<string, unknown>) : {}
  return {
    code: typeof value.code === 'string' ? value.code : null,
    detail: typeof value.detail === 'string' ? value.detail : null,
    params:
      value.params && typeof value.params === 'object'
        ? (value.params as Record<string, unknown>)
        : {},
  }
}

function positive(value: unknown): number | null {
  const number = Number(value)
  return Number.isFinite(number) && number > 0 ? number : null
}

interface FetchResult<T> {
  data?: T
  error?: unknown
  response: Response
}

/** Resolves to the response data, or throws an ApiError. */
export async function unwrap<T>(
  request: Promise<FetchResult<T>>,
  onResponse?: (response: Response) => void,
): Promise<T> {
  let result: FetchResult<T>
  try {
    result = await request
  } catch {
    throw new ApiError(0)
  }
  const { response } = result
  if (response.ok) {
    onResponse?.(response)
    return result.data as T
  }
  const body = errorBody(result.error)
  throw new ApiError(response.status, {
    ...body,
    retryAfter: positive(body.params.retry_after) ?? positive(response.headers.get('Retry-After')),
  })
}

export function isApiError(error: unknown, status?: number): error is ApiError {
  return error instanceof ApiError && (status === undefined || error.status === status)
}

// --- Session ----------------------------------------------------------------

// A 401 from these endpoints is an answer (wrong password, bad invite), not an
// expired session.
const SESSIONLESS = ['/api/v1/auth/login', '/api/v1/auth/setup', '/api/v1/auth/invites/']

type UnauthorizedListener = () => void
const unauthorizedListeners = new Set<UnauthorizedListener>()

/** Called whenever the API says the session is missing or expired. */
export function onUnauthorized(listener: UnauthorizedListener): () => void {
  unauthorizedListeners.add(listener)
  return () => unauthorizedListeners.delete(listener)
}

const twoStepListeners = new Set<UnauthorizedListener>()

/** Called whenever a workspace turns out to require two-step verification this person lacks. */
export function onTwoStepRequired(listener: UnauthorizedListener): () => void {
  twoStepListeners.add(listener)
  return () => twoStepListeners.delete(listener)
}

api.use({
  async onResponse({ request, response }) {
    if (response.status === 403 && twoStepListeners.size > 0) {
      const body: unknown = await response
        .clone()
        .json()
        .catch(() => null)
      if (errorBody(body).code === 'workspace.two_step_required') {
        for (const listener of twoStepListeners) listener()
      }
      return
    }
    if (response.status !== 401) return
    const { pathname } = new URL(request.url, window.location.origin)
    if (SESSIONLESS.some((path) => pathname.startsWith(path))) return
    for (const listener of unauthorizedListeners) listener()
  },
})
