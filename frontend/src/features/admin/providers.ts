/** Input rules of identity providers, matching what the API accepts, so mistakes show early. */

const DOMAIN = /^[a-z0-9]([a-z0-9-]*[a-z0-9])?(\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)+$/

/** Domains from text typed with commas, spaces or lines between them. A leading @ is dropped. */
export function parseDomains(text: string): string[] {
  const domains = text
    .split(/[\s,;]+/)
    .map((item) => item.trim().replace(/^@/, '').toLowerCase())
    .filter(Boolean)
  return [...new Set(domains)]
}

/** The first of these that is not a domain name, or undefined when all are fine. */
export function firstInvalidDomain(domains: string[]): string | undefined {
  return domains.find((domain) => !DOMAIN.test(domain) || domain.length > 253)
}

/** An https address without query or fragment; http is accepted only on this machine. */
export function isIssuer(value: string): boolean {
  let url: URL
  try {
    url = new URL(value.trim())
  } catch {
    return false
  }
  const local = url.hostname === 'localhost' || url.hostname === '127.0.0.1'
  const allowed = url.protocol === 'https:' || (url.protocol === 'http:' && local)
  return allowed && !url.search && !url.hash
}

export const DEFAULT_SCOPES = ['openid', 'email', 'profile']

export function parseScopes(text: string): string[] {
  return [...new Set(text.split(/[\s,]+/).filter(Boolean))]
}

/** The API needs openid and email to find out who signed in. */
export function hasRequiredScopes(scopes: string[]): boolean {
  return scopes.includes('openid') && scopes.includes('email')
}

/** The redirect address of this server when no provider has told it yet. */
export function defaultRedirectUri(origin: string): string {
  return `${origin.replace(/\/$/, '')}/api/v1/auth/oidc/callback`
}
