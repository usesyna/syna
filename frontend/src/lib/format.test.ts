import { describe, expect, it } from 'vitest'
import { formatBytes, formatCost, formatList, formatRelative } from './format'

describe('formatBytes', () => {
  it('picks the largest unit above one', () => {
    expect(formatBytes(0, 'en')).toBe('0 bytes')
    expect(formatBytes(1500, 'en')).toBe('1.5 kB')
    expect(formatBytes(2_000_000_000, 'en')).toBe('2 GB')
  })
})

describe('formatCost', () => {
  it('keeps fractions of a cent visible', () => {
    expect(formatCost(0.0012, 'en')).toBe('$0.0012')
    expect(formatCost(3.5, 'en')).toBe('$3.50')
  })
})

describe('formatRelative', () => {
  const now = Date.parse('2026-01-10T12:00:00Z')
  it('uses the nearest unit', () => {
    expect(formatRelative('2026-01-10T11:57:00Z', 'en', now)).toBe('3 minutes ago')
    expect(formatRelative('2026-01-13T12:00:00Z', 'en', now)).toBe('in 3 days')
  })
})

describe('formatList', () => {
  it('lists names as the language does', () => {
    expect(formatList(['Restricted', 'Confidential'], 'en')).toBe('Restricted and Confidential')
    expect(formatList(['Internal', 'Restricted', 'Confidential'], 'en')).toBe(
      'Internal, Restricted, and Confidential',
    )
    expect(formatList(['Riservato', 'Confidenziale'], 'it')).toBe('Riservato e Confidenziale')
    expect(formatList(['Interno', 'Riservato', 'Confidenziale'], 'it')).toBe(
      'Interno, Riservato e Confidenziale',
    )
    expect(formatList(['Confidential'], 'en')).toBe('Confidential')
  })
})
