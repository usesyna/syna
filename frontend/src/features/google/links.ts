/** Connecting a Google account: where the button leads and what a failure means. */

/** The address that starts connecting at Google; the browser navigates to it. */
export function googleConnectUrl(next: string | null): string {
  const base = '/api/v1/google/connect'
  return next ? `${base}?next=${encodeURIComponent(next)}` : base
}

/** Every `google_error` the API can send back, mapped to the key of its message. */
const ERROR_KEYS = {
  'google.not_configured': 'notConfigured',
  'google.invalid_state': 'invalidState',
  'google.denied': 'denied',
  'google.scope_denied': 'scopeDenied',
  'google.scope_unexpected': 'scopeUnexpected',
  'google.refused': 'refused',
  'google.email_missing': 'emailMissing',
  'google.unreachable': 'unreachable',
} as const

export type GoogleErrorKey = (typeof ERROR_KEYS)[keyof typeof ERROR_KEYS] | 'unknown'

export function googleErrorKey(code: string): GoogleErrorKey {
  return (ERROR_KEYS as Record<string, GoogleErrorKey>)[code] ?? 'unknown'
}

/** What the API added to the address on the way back, and the address without it. */
export function readReturn(search: string): {
  connected: boolean
  error: string | null
  search: string
} | null {
  const params = new URLSearchParams(search)
  const connected = params.get('google') === 'connected'
  const error = params.get('google_error')
  if (!params.has('google') && error === null) return null
  params.delete('google')
  params.delete('google_error')
  const rest = params.toString()
  return { connected, error, search: rest ? `?${rest}` : '' }
}
