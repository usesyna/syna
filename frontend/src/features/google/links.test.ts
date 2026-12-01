import { describe, expect, it } from 'vitest'
import { googleConnectUrl, googleErrorKey, readReturn } from './links'

describe('googleConnectUrl', () => {
  it('carries the page to come back to', () => {
    expect(googleConnectUrl('/w/acme/c/1?x=1')).toBe(
      '/api/v1/google/connect?next=%2Fw%2Facme%2Fc%2F1%3Fx%3D1',
    )
    expect(googleConnectUrl(null)).toBe('/api/v1/google/connect')
  })
})

describe('googleErrorKey', () => {
  it('knows the codes of the API and falls back for anything else', () => {
    expect(googleErrorKey('google.scope_denied')).toBe('scopeDenied')
    expect(googleErrorKey('google.something_new')).toBe('unknown')
  })
})

describe('readReturn', () => {
  it('reads how connecting went and keeps the rest of the address', () => {
    expect(readReturn('?x=1&google=connected')).toEqual({
      connected: true,
      error: null,
      search: '?x=1',
    })
    expect(readReturn('?google_error=google.denied')).toEqual({
      connected: false,
      error: 'google.denied',
      search: '',
    })
  })

  it('is nothing when the address carries neither', () => {
    expect(readReturn('?x=1')).toBeNull()
    expect(readReturn('')).toBeNull()
  })
})
