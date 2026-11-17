import { describe, expect, it } from 'vitest'
import { expiryFrom, isExpired } from './tokens'

describe('expiryFrom', () => {
  const now = new Date('2026-01-01T10:00:00Z')

  it('adds the chosen number of days', () => {
    expect(expiryFrom('30', now)).toBe('2026-01-31T10:00:00.000Z')
    expect(expiryFrom('365', now)).toBe('2027-01-01T10:00:00.000Z')
  })

  it('leaves a token without expiry', () => {
    expect(expiryFrom('never', now)).toBeNull()
  })
})

describe('isExpired', () => {
  const now = new Date('2026-01-01T10:00:00Z')

  it('compares with now', () => {
    expect(isExpired({ expires_at: '2025-12-31T10:00:00Z' }, now)).toBe(true)
    expect(isExpired({ expires_at: '2026-01-02T10:00:00Z' }, now)).toBe(false)
    expect(isExpired({ expires_at: null }, now)).toBe(false)
  })
})
