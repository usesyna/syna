import { describe, expect, it } from 'vitest'
import { atWallClock, clearAfterMoment, describeUntil, pauseUntil } from './time'

const ROME = 'Europe/Rome'
const NEW_YORK = 'America/New_York'

describe('clear after', () => {
  // Tuesday 17 November 2026, 15:20 in Rome.
  const tuesday = new Date('2026-11-17T14:20:00Z')

  it('adds minutes and hours to now', () => {
    expect(clearAfterMoment('30m', tuesday, ROME)?.toISOString()).toBe('2026-11-17T14:50:00.000Z')
    expect(clearAfterMoment('1h', tuesday, ROME)?.toISOString()).toBe('2026-11-17T15:20:00.000Z')
    expect(clearAfterMoment('4h', tuesday, ROME)?.toISOString()).toBe('2026-11-17T18:20:00.000Z')
    expect(clearAfterMoment('never', tuesday, ROME)).toBeNull()
  })

  it('ends today at midnight in the person’s time zone', () => {
    expect(clearAfterMoment('today', tuesday, ROME)?.toISOString()).toBe('2026-11-17T23:00:00.000Z')
    // In New York it is still 09:20 on Tuesday.
    expect(clearAfterMoment('today', tuesday, NEW_YORK)?.toISOString()).toBe(
      '2026-11-18T05:00:00.000Z',
    )
  })

  it('ends this week when Sunday ends, also on a Monday and a Sunday', () => {
    expect(clearAfterMoment('week', tuesday, ROME)?.toISOString()).toBe('2026-11-22T23:00:00.000Z')
    const monday = new Date('2026-11-16T08:00:00Z')
    expect(clearAfterMoment('week', monday, ROME)?.toISOString()).toBe('2026-11-22T23:00:00.000Z')
    const sunday = new Date('2026-11-22T20:00:00Z')
    expect(clearAfterMoment('week', sunday, ROME)?.toISOString()).toBe('2026-11-22T23:00:00.000Z')
  })

  it('follows the change to summer time', () => {
    // Saturday 28 March 2026, 12:00 in Rome; clocks go forward that night.
    const saturday = new Date('2026-03-28T11:00:00Z')
    expect(clearAfterMoment('today', saturday, ROME)?.toISOString()).toBe(
      '2026-03-28T23:00:00.000Z',
    )
    expect(clearAfterMoment('week', saturday, ROME)?.toISOString()).toBe('2026-03-29T22:00:00.000Z')
    expect(pauseUntil('tomorrow', saturday, ROME).toISOString()).toBe('2026-03-29T07:00:00.000Z')
  })
})

describe('pause until', () => {
  const tuesday = new Date('2026-11-17T14:20:00Z')

  it('pauses for a while, until tomorrow morning or next Monday morning', () => {
    expect(pauseUntil('30m', tuesday, ROME).toISOString()).toBe('2026-11-17T14:50:00.000Z')
    expect(pauseUntil('2h', tuesday, ROME).toISOString()).toBe('2026-11-17T16:20:00.000Z')
    expect(pauseUntil('tomorrow', tuesday, ROME).toISOString()).toBe('2026-11-18T08:00:00.000Z')
    expect(pauseUntil('nextWeek', tuesday, ROME).toISOString()).toBe('2026-11-23T08:00:00.000Z')
  })
})

describe('until', () => {
  const now = atWallClock(ROME, 2026, 11, 17, 15, 20)

  it('reads as a time today, the end of today, tomorrow or a later day', () => {
    expect(describeUntil(atWallClock(ROME, 2026, 11, 17, 16, 30), now, 'en-GB', ROME)).toEqual({
      kind: 'time',
      time: '16:30',
    })
    expect(describeUntil(atWallClock(ROME, 2026, 11, 18), now, 'en-GB', ROME)).toEqual({
      kind: 'endOfToday',
    })
    expect(describeUntil(atWallClock(ROME, 2026, 11, 18, 9), now, 'en-GB', ROME)).toEqual({
      kind: 'tomorrow',
      time: '09:00',
    })
    expect(describeUntil(atWallClock(ROME, 2026, 11, 23), now, 'en-GB', ROME)).toEqual({
      kind: 'endOfDay',
      day: 'Sunday',
    })
    expect(describeUntil(atWallClock(ROME, 2026, 11, 23), now, 'it', ROME)).toEqual({
      kind: 'endOfDay',
      day: 'domenica',
    })
  })
})
