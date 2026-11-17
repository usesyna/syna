import { describe, expect, it } from 'vitest'
import {
  defaultRedirectUri,
  firstInvalidDomain,
  hasRequiredScopes,
  isIssuer,
  parseDomains,
  parseScopes,
} from './providers'

describe('parseDomains', () => {
  it('accepts commas, spaces and lines, in any case, with or without @', () => {
    expect(parseDomains('Acme.com, @acme.io\nacme.com;  Example.org')).toEqual([
      'acme.com',
      'acme.io',
      'example.org',
    ])
  })

  it('is empty for nothing', () => {
    expect(parseDomains('  ')).toEqual([])
  })
})

describe('firstInvalidDomain', () => {
  it('finds what is not a domain', () => {
    expect(firstInvalidDomain(['acme.com', 'localhost', 'x.io'])).toBe('localhost')
    expect(firstInvalidDomain(['acme.com', 'a b.com'])).toBe('a b.com')
    expect(firstInvalidDomain(['acme.com', 'sub.acme.co.uk'])).toBeUndefined()
  })
})

describe('isIssuer', () => {
  it('wants https, with http only on this machine', () => {
    expect(isIssuer('https://login.acme.com')).toBe(true)
    expect(isIssuer('https://login.acme.com/realms/main')).toBe(true)
    expect(isIssuer('http://localhost:9000')).toBe(true)
    expect(isIssuer('http://login.acme.com')).toBe(false)
    expect(isIssuer('login.acme.com')).toBe(false)
    expect(isIssuer('https://login.acme.com/?x=1')).toBe(false)
  })
})

describe('scopes', () => {
  it('splits and checks the ones the API needs', () => {
    expect(parseScopes('openid email  profile, openid')).toEqual(['openid', 'email', 'profile'])
    expect(hasRequiredScopes(['openid', 'email'])).toBe(true)
    expect(hasRequiredScopes(['openid', 'profile'])).toBe(false)
  })
})

describe('defaultRedirectUri', () => {
  it('is the callback of this server', () => {
    expect(defaultRedirectUri('https://syna.acme.com/')).toBe(
      'https://syna.acme.com/api/v1/auth/oidc/callback',
    )
  })
})
