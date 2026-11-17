import { describe, expect, it } from 'vitest'
import { formatWait, ssoErrorKey, ssoStartUrl } from './sso'

describe('ssoStartUrl', () => {
  it('carries the page to land on', () => {
    expect(ssoStartUrl('abc', '/w/acme?x=1')).toBe(
      '/api/v1/auth/oidc/abc/start?next=%2Fw%2Facme%3Fx%3D1',
    )
  })

  it('has no destination when there is none', () => {
    expect(ssoStartUrl('abc', null)).toBe('/api/v1/auth/oidc/abc/start')
  })
})

describe('ssoErrorKey', () => {
  it('knows the codes of the API and falls back for anything else', () => {
    expect(ssoErrorKey('oidc.link_refused')).toBe('linkRefused')
    expect(ssoErrorKey('auth.account_deactivated')).toBe('deactivated')
    expect(ssoErrorKey('something.new')).toBe('unknown')
  })
})

describe('formatWait', () => {
  it('reads as minutes and seconds', () => {
    expect(formatWait(247)).toBe('4:07')
    expect(formatWait(9.2)).toBe('0:10')
    expect(formatWait(0)).toBe('0:00')
  })
})
