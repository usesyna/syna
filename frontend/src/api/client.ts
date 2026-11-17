import createClient from 'openapi-fetch'
import type { components, paths } from './schema'

export type Schemas = components['schemas']

export const api = createClient<paths>({
  // Same origin: the dev server and the production proxy both serve /api.
  baseUrl: window.location.origin,
  credentials: 'include',
})

/** A failed API call. `status` is 0 when the server could not be reached. */
export class ApiError extends Error {
  readonly status: number
  /** The `detail` of the response when it is a sentence, for matching known cases. */
  readonly detail: string | null
  /** Seconds to wait before retrying, from the Retry-After header. */
  readonly retryAfter: number | null

  constructor(status: number, detail: string | null = null, retryAfter: number | null = null) {
    super(detail ?? `Request failed with status ${status}`)
    this.name = 'ApiError'
    this.status = status
    this.detail = detail
    this.retryAfter = retryAfter
  }
}

function detailOf(body: unknown): string | null {
  if (body && typeof body === 'object' && 'detail' in body) {
    const { detail } = body as { detail: unknown }
    if (typeof detail === 'string') return detail
  }
  return null
}

interface FetchResult<T> {
  data?: T
  error?: unknown
  response: Response
}

/** Resolves to the response data, or throws an ApiError. */
export async function unwrap<T>(request: Promise<FetchResult<T>>): Promise<T> {
  let result: FetchResult<T>
  try {
    result = await request
  } catch {
    throw new ApiError(0)
  }
  const { response } = result
  if (response.ok) return result.data as T
  const retryAfter = Number(response.headers.get('Retry-After'))
  throw new ApiError(
    response.status,
    detailOf(result.error),
    Number.isFinite(retryAfter) && retryAfter > 0 ? retryAfter : null,
  )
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

api.use({
  onResponse({ request, response }) {
    if (response.status !== 401) return
    const { pathname } = new URL(request.url, window.location.origin)
    if (SESSIONLESS.some((path) => pathname.startsWith(path))) return
    for (const listener of unauthorizedListeners) listener()
  },
})
