import type { TFunction } from 'i18next'
import { describe, expect, it } from 'vitest'
import { dayLabel, formatClock, formatMoment } from './time'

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

describe('formatMoment', () => {
  it('says the time today, then the day, then the date', () => {
    const at = (...date: [number, number, number, number, number]) =>
      new Date(...date).toISOString()
    expect(formatMoment(at(2026, 10, 17, 9, 5), 'it', t, now)).toBe('09:05')
    expect(formatMoment(at(2026, 10, 16, 9, 5), 'it', t, now)).toBe('Ieri')
    expect(formatMoment(at(2026, 10, 13, 9, 5), 'it', t, now)).toBe('venerdì')
    expect(formatMoment(at(2026, 9, 3, 9, 5), 'en', t, now)).toBe('Oct 3')
    expect(formatMoment(at(2025, 9, 3, 9, 5), 'en', t, now)).toBe('Oct 3, 2025')
  })
})

describe('formatClock', () => {
  it('leaves the part of the day to the message above', () => {
    const at = new Date(2026, 10, 17, 14, 32).toISOString()
    expect(formatClock(at, 'en')).toBe('2:32')
    expect(formatClock(at, 'it')).toBe('14:32')
  })
})
