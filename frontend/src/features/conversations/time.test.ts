import type { TFunction } from 'i18next'
import { describe, expect, it } from 'vitest'
import { dayLabel } from './time'

const t = ((key: string) =>
  key === 'time.yesterday' ? 'Ieri' : 'Oggi') as TFunction<'conversations'>
const now = new Date(2026, 10, 17, 12)

describe('dayLabel', () => {
  it('starts every separator with a capital, weekdays included', () => {
    expect(dayLabel(new Date(2026, 10, 16, 9).toISOString(), 'it', t, now)).toBe('Ieri')
    expect(dayLabel(new Date(2026, 10, 14, 9).toISOString(), 'it', t, now)).toBe('Sabato')
    expect(dayLabel(new Date(2026, 9, 3, 9).toISOString(), 'it', t, now)).toBe('Sabato 3 ottobre')
  })
})
