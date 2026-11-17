import { describe, expect, it } from 'vitest'
import { nextRuns } from './schedule'

const after = new Date('2026-11-17T10:00:00Z') // a Tuesday

describe('the next runs of a schedule', () => {
  it('follows the wall clock of the time zone', () => {
    const runs = nextRuns(
      {
        type: 'schedule',
        every: 'weekly',
        weekday: 'monday',
        time: '08:00',
        interval_minutes: null,
      },
      'Europe/Rome',
      after,
    )
    expect(runs.map((run) => run.toISOString())).toEqual([
      '2026-11-23T07:00:00.000Z',
      '2026-11-30T07:00:00.000Z',
      '2026-12-07T07:00:00.000Z',
    ])
  })

  it('skips today when the time has passed', () => {
    const runs = nextRuns(
      { type: 'schedule', every: 'daily', time: '09:00', weekday: null, interval_minutes: null },
      'UTC',
      after,
      2,
    )
    expect(runs.map((run) => run.toISOString())).toEqual([
      '2026-11-18T09:00:00.000Z',
      '2026-11-19T09:00:00.000Z',
    ])
  })

  it('keeps the local time across a change of offset', () => {
    const runs = nextRuns(
      { type: 'schedule', every: 'daily', time: '08:00', weekday: null, interval_minutes: null },
      'Europe/Rome',
      new Date('2026-03-28T12:00:00Z'),
      2,
    )
    expect(runs.map((run) => run.toISOString())).toEqual([
      '2026-03-29T06:00:00.000Z',
      '2026-03-30T06:00:00.000Z',
    ])
  })

  it('adds the interval for every few minutes', () => {
    const runs = nextRuns(
      { type: 'schedule', every: 'interval', interval_minutes: 30, time: null, weekday: null },
      'UTC',
      after,
      2,
    )
    expect(runs.map((run) => run.toISOString())).toEqual([
      '2026-11-17T10:30:00.000Z',
      '2026-11-17T11:00:00.000Z',
    ])
  })
})
