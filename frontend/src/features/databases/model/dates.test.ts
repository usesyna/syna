import { describe, expect, it } from 'vitest'
import {
  addMonths,
  daySpan,
  layoutSpans,
  daysBetween,
  monthGrid,
  parseIso,
  shiftIso,
  startOfWeek,
  timelineRange,
  toIsoDay,
  weekDays,
} from './dates'

describe('day arithmetic', () => {
  it('reads and writes days in local time', () => {
    expect(toIsoDay(parseIso('2026-03-29'))).toBe('2026-03-29')
    expect(parseIso('2026-03-29').getHours()).toBe(0)
  })

  it('counts calendar days across daylight saving changes', () => {
    expect(daysBetween(new Date(2026, 2, 28), new Date(2026, 2, 30))).toBe(2)
    expect(daysBetween(new Date(2026, 9, 24), new Date(2026, 9, 26))).toBe(2)
  })

  it('adds months without overflowing short months', () => {
    expect(toIsoDay(addMonths(new Date(2026, 0, 31), 1))).toBe('2026-02-28')
    expect(toIsoDay(addMonths(new Date(2028, 0, 31), 1))).toBe('2028-02-29')
  })

  it('builds weeks from the first day of the locale', () => {
    expect(toIsoDay(startOfWeek(new Date(2026, 10, 18), 1))).toBe('2026-11-16')
    expect(toIsoDay(startOfWeek(new Date(2026, 10, 18), 0))).toBe('2026-11-15')
    expect(weekDays(new Date(2026, 10, 18), 1).map(toIsoDay)[6]).toBe('2026-11-22')
    const grid = monthGrid(new Date(2026, 10, 1), 1)
    expect(grid).toHaveLength(6)
    expect(toIsoDay(grid[0]![0]!)).toBe('2026-10-26')
  })

  it('moves stored dates by days, keeping their kind', () => {
    expect(shiftIso('2026-12-30', 3)).toBe('2027-01-02')
    expect(shiftIso('2026-12-30T09:00:00Z', 1)).toBe('2026-12-31T09:00:00Z')
  })

  it('reads spans, with a missing or earlier end as one day', () => {
    const span = daySpan({ start: '2026-11-17', end: '2026-11-19' })!
    expect(daysBetween(span.start, span.end)).toBe(2)
    const single = daySpan({ start: '2026-11-17', end: null })!
    expect(daysBetween(single.start, single.end)).toBe(0)
    expect(daySpan(null)).toBeNull()
  })

  it('shows a timeline from a month before the moment', () => {
    const range = timelineRange(new Date(2026, 10, 17), 'month')
    expect(toIsoDay(range.start)).toBe('2026-09-01')
    expect(range.days).toBe(181)
  })
})

describe('laying out spans', () => {
  it('puts overlapping items on separate lanes and clips them to the week', () => {
    const first = new Date(2026, 10, 16)
    const placed = layoutSpans(
      [
        { id: 'a', start: new Date(2026, 10, 14), end: new Date(2026, 10, 17) },
        { id: 'b', start: new Date(2026, 10, 17), end: new Date(2026, 10, 18) },
        { id: 'c', start: new Date(2026, 10, 19), end: new Date(2026, 10, 25) },
        { id: 'd', start: new Date(2026, 10, 30), end: new Date(2026, 10, 30) },
      ],
      first,
      7,
    )
    expect(placed).toEqual([
      { id: 'a', column: 0, span: 2, lane: 0, continuesBefore: true, continuesAfter: false },
      { id: 'b', column: 1, span: 2, lane: 1, continuesBefore: false, continuesAfter: false },
      { id: 'c', column: 3, span: 4, lane: 0, continuesBefore: false, continuesAfter: true },
    ])
  })
})
