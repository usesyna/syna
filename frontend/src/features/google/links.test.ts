import { describe, expect, it } from 'vitest'
import { googleErrorKey, readReturn } from './links'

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
