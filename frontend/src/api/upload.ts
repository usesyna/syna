import { ApiError } from './client'

interface PostFormOptions {
  /** Called as the body goes out, from 0 to 1. */
  onProgress?: (fraction: number) => void
  /** Aborting rejects with an AbortError. */
  signal?: AbortSignal
}

function parseJson(text: string): unknown {
  try {
    return JSON.parse(text) as unknown
  } catch {
    return null
  }
}

function errorFrom(status: number, body: unknown, retryHeader: string | null): ApiError {
  const value = body && typeof body === 'object' ? (body as Record<string, unknown>) : {}
  const params =
    value.params && typeof value.params === 'object'
      ? (value.params as Record<string, unknown>)
      : {}
  const wait = Number(params.retry_after ?? retryHeader)
  return new ApiError(status, {
    code: typeof value.code === 'string' ? value.code : null,
    detail: typeof value.detail === 'string' ? value.detail : null,
    params,
    retryAfter: Number.isFinite(wait) && wait > 0 ? wait : null,
  })
}

/**
 * Posts a multipart form and reports how much of it has gone out, which
 * `fetch` cannot. Resolves to the JSON answer or throws an ApiError, like the
 * API client does, so errors read the same everywhere.
 */
export function postForm<T>(
  url: string,
  body: FormData,
  { onProgress, signal }: PostFormOptions = {},
): Promise<T> {
  return new Promise((resolve, reject) => {
    if (signal?.aborted) {
      reject(new DOMException('Upload cancelled', 'AbortError'))
      return
    }
    const request = new XMLHttpRequest()
    request.open('POST', url)
    request.withCredentials = true
    request.setRequestHeader('Accept', 'application/json')
    request.upload.onprogress = (event) => {
      if (event.lengthComputable && event.total > 0) onProgress?.(event.loaded / event.total)
    }
    request.onload = () => {
      const answer = parseJson(request.responseText)
      if (request.status >= 200 && request.status < 300) resolve(answer as T)
      else reject(errorFrom(request.status, answer, request.getResponseHeader('Retry-After')))
    }
    request.onerror = () => reject(new ApiError(0))
    request.ontimeout = () => reject(new ApiError(0))
    const abort = () => request.abort()
    request.onabort = () => reject(new DOMException('Upload cancelled', 'AbortError'))
    signal?.addEventListener('abort', abort, { once: true })
    request.onloadend = () => signal?.removeEventListener('abort', abort)
    request.send(body)
  })
}

export function isAbort(error: unknown): boolean {
  return error instanceof DOMException && error.name === 'AbortError'
}
