import { describe, expect, it } from 'vitest'
import { shortDate, timeAgo } from './time'

const now = Date.parse('2026-11-17T12:00:00Z')

describe('timeAgo', () => {
  it('says how long ago, in plain words', () => {
    expect(timeAgo('2026-11-17T11:59:50Z', 'en', now)).toBe('now')
    expect(timeAgo('2026-11-17T11:56:00Z', 'en', now)).toBe('4 minutes ago')
    expect(timeAgo('2026-11-16T12:00:00Z', 'en', now)).toBe('yesterday')
    expect(timeAgo('2026-11-17T09:00:00Z', 'it', now)).toBe('3 ore fa')
  })
})

describe('shortDate', () => {
  it('leaves out the year of this year', () => {
    expect(shortDate('2026-10-02T10:00:00Z', 'en', new Date(now))).toBe('Oct 2')
    expect(shortDate('2025-10-02T10:00:00Z', 'en', new Date(now))).toBe('Oct 2, 2025')
  })
})
