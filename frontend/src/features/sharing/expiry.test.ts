import { describe, expect, it } from 'vitest'
import { expiryChoiceOf, expiryFrom } from './expiry'

const NOW = Date.parse('2026-03-10T12:00:00Z')

describe('expiryFrom', () => {
  it('has no expiry for "never"', () => {
    expect(expiryFrom('never', '', NOW)).toBeNull()
  })

  it('counts days from now', () => {
    expect(expiryFrom('7', '', NOW)).toBe('2026-03-17T12:00:00.000Z')
  })

  it('ends a chosen day at its last second, local time', () => {
    const value = expiryFrom('date', '2026-04-01', NOW)!
    const end = new Date(value)
    expect([end.getFullYear(), end.getMonth(), end.getDate(), end.getHours()]).toEqual([
      2026, 3, 1, 23,
    ])
  })

  it('refuses a missing or past day', () => {
    expect(expiryFrom('date', '', NOW)).toBeUndefined()
    expect(expiryFrom('date', '2020-01-01', NOW)).toBeUndefined()
  })
})

describe('expiryChoiceOf', () => {
  it('shows an expiry as a date', () => {
    expect(expiryChoiceOf(null)).toBe('never')
    expect(expiryChoiceOf('2026-04-01T21:59:59Z')).toBe('date')
  })
})
