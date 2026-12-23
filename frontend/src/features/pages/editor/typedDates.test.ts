import { describe, expect, it } from 'vitest'
import { fieldsOf, fromFields, typedDates } from './typedDates'

// A Wednesday.
const NOW = new Date(2026, 11, 23, 10, 0)
const local = (values: string[]) => values.map((value) => value.replace(/(T..:..).*/, '$1'))

describe('typedDates', () => {
  it.each([
    ['oggi', ['2026-12-23']],
    ['domani', ['2026-12-24']],
    ['tomorrow', ['2026-12-24']],
    ['domani alle 9', ['2026-12-24T09:00']],
    ['domani 9', ['2026-12-24T09:00']],
    ['tomorrow at 2:30 pm', ['2026-12-24T14:30']],
    ['dom', ['2026-12-24', '2026-12-27']],
    ['venerdì', ['2026-12-25']],
    ['wed', ['2026-12-30']],
    ['24/12', ['2026-12-24']],
    ['12/24', ['2026-12-24']],
    ['3 gennaio 14:30', ['2027-01-03T14:30']],
    ['jan 3', ['2027-01-03']],
    ['2027-02-01', ['2027-02-01']],
    ['alle 9', ['2026-12-24T09:00']],
    ['at 11', ['2026-12-23T11:00']],
  ])('reads %s', (typed, dates) => {
    expect(local(typedDates(typed, NOW))).toEqual(dates)
  })

  it.each(['', 'do', '9', '31/02', 'domani alle 27', 'Report 2026', 'Daniel'])(
    'takes %s for something else',
    (typed) => {
      expect(typedDates(typed, NOW)).toEqual([])
    },
  )

  it('goes through its fields and back', () => {
    const moment = typedDates('domani alle 9', NOW)[0]!
    const { day, time } = fieldsOf(moment)
    expect([day, time]).toEqual(['2026-12-24', '09:00'])
    expect(fromFields(day, time)).toBe(moment)
    expect(fromFields('2026-12-24', '')).toBe('2026-12-24')
    expect(fromFields('', '09:00')).toBeNull()
  })
})
