/** Single sign-on from the sign-in screen: where the buttons lead and what a failure means. */

const NEXT_KEY = 'syna.sso.next'

/** The address that starts a sign-in at an identity provider; the browser navigates to it. */
export function ssoStartUrl(providerId: string, next: string | null): string {
  const base = `/api/v1/auth/oidc/${encodeURIComponent(providerId)}/start`
  return next ? `${base}?next=${encodeURIComponent(next)}` : base
}

/** Every `sso_error` the API can send, mapped to the key of its message in the auth namespace. */
const SSO_ERROR_KEYS = {
  'oidc.provider_unavailable': 'providerUnavailable',
  'oidc.invalid_state': 'invalidState',
  'oidc.provider_error': 'providerError',
  'oidc.email_missing': 'emailMissing',
  'oidc.email_not_verified': 'emailNotVerified',
  'oidc.link_refused': 'linkRefused',
  'oidc.provider_unreachable': 'providerUnreachable',
  'oidc.provider_blocked': 'providerBlocked',
  'oidc.token_exchange_failed': 'tokenExchangeFailed',
  'oidc.invalid_id_token': 'invalidIdToken',
  'oidc.invitation_required': 'invitationRequired',
  'auth.account_deactivated': 'deactivated',
  'request.conflict': 'conflict',
} as const

export type SsoErrorKey = (typeof SSO_ERROR_KEYS)[keyof typeof SSO_ERROR_KEYS] | 'unknown'

export function ssoErrorKey(code: string): SsoErrorKey {
  return (SSO_ERROR_KEYS as Record<string, SsoErrorKey>)[code] ?? 'unknown'
}

/**
 * The API sends a failed sign-in back to /login without the page the person wanted, so the
 * destination waits in this tab until they come back.
 */
export function rememberSsoNext(next: string | null): void {
  try {
    if (next) sessionStorage.setItem(NEXT_KEY, next)
    else sessionStorage.removeItem(NEXT_KEY)
  } catch {
    // storage unavailable
  }
}

export function recallSsoNext(): string | null {
  try {
    return sessionStorage.getItem(NEXT_KEY)
  } catch {
    return null
  }
}

/** 4:07 for a wait of 247 seconds. */
export function formatWait(seconds: number): string {
  const total = Math.max(0, Math.ceil(seconds))
  const minutes = Math.floor(total / 60)
  return `${minutes}:${String(total % 60).padStart(2, '0')}`
}
