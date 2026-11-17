import { describe, expect, it } from 'vitest'
import { paths, safeNext } from './paths'

describe('safeNext', () => {
  it('keeps paths of this app', () => {
    expect(safeNext('/w/acme/ask?x=1')).toBe('/w/acme/ask?x=1')
  })

  it('refuses other sites and garbage', () => {
    expect(safeNext('https://evil.example')).toBeNull()
    expect(safeNext('//evil.example')).toBeNull()
    expect(safeNext('/\\evil.example')).toBeNull()
    expect(safeNext('')).toBeNull()
    expect(safeNext(null)).toBeNull()
  })
})

describe('paths', () => {
  it('encodes the page to return to', () => {
    expect(paths.login('/w/acme?tab=1')).toBe('/login?next=%2Fw%2Facme%3Ftab%3D1')
  })
})
