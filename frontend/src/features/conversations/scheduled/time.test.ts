import { describe, expect, it } from 'vitest'
import { earliest, fromFields, instantFrom, presets, toFields, zonedParts } from './time'

describe('wall clock in a zone', () => {
  it('reads the clock of an instant in Rome and in New York', () => {
    const instant = new Date('2026-11-17T08:30:00Z')
    expect(zonedParts(instant, 'Europe/Rome')).toMatchObject({ day: 17, hour: 9, minute: 30 })
    expect(zonedParts(instant, 'America/New_York')).toMatchObject({ day: 17, hour: 3, minute: 30 })
  })

  it('turns a wall clock back into the instant, winter and summer', () => {
    expect(
      instantFrom(
        { year: 2026, month: 11, day: 18, hour: 9, minute: 0 },
        'Europe/Rome',
      ).toISOString(),
    ).toBe('2026-11-18T08:00:00.000Z')
    expect(
      instantFrom(
        { year: 2026, month: 7, day: 18, hour: 9, minute: 0 },
        'Europe/Rome',
      ).toISOString(),
    ).toBe('2026-07-18T07:00:00.000Z')
  })

  it('crosses a change of clock on the right side', () => {
    // Europe/Rome went back to winter time on 2026-10-25: 09:00 that day is UTC+1.
    expect(
      instantFrom(
        { year: 2026, month: 10, day: 25, hour: 9, minute: 0 },
        'Europe/Rome',
      ).toISOString(),
    ).toBe('2026-10-25T08:00:00.000Z')
  })

  it('round trips through form fields and refuses an incomplete one', () => {
    const at = fromFields('2026-11-18', '09:15', 'Europe/Rome')!
    expect(toFields(at, 'Europe/Rome')).toEqual({ date: '2026-11-18', time: '09:15' })
    expect(fromFields('2026-11-18', '', 'Europe/Rome')).toBeNull()
  })
})

describe('presets', () => {
  it('offers tomorrow at 9 and next Monday at 9 on a Tuesday afternoon in Rome', () => {
    const now = new Date('2026-11-17T14:00:00Z') // Tuesday
    const list = presets(now, 'Europe/Rome')
    expect(list.map((item) => item.id)).toEqual(['in30', 'in3h', 'tomorrow', 'monday'])
    expect(list[2]!.at.toISOString()).toBe('2026-11-18T08:00:00.000Z')
    expect(list[3]!.at.toISOString()).toBe('2026-11-23T08:00:00.000Z')
  })

  it('does not repeat Monday when tomorrow is Monday', () => {
    const sunday = new Date('2026-11-22T10:00:00Z')
    expect(presets(sunday, 'Europe/Rome').map((item) => item.id)).toEqual([
      'in30',
      'in3h',
      'tomorrow',
    ])
  })

  it('uses the day of the workspace, not of the browser', () => {
    // 23:30 UTC on Tuesday is already Wednesday morning in Tokyo.
    const now = new Date('2026-11-17T23:30:00Z')
    const tomorrow = presets(now, 'Asia/Tokyo').find((item) => item.id === 'tomorrow')!
    expect(toFields(tomorrow.at, 'Asia/Tokyo').date).toBe('2026-11-19')
  })

  it('accepts nothing earlier than a minute from now', () => {
    const now = new Date('2026-11-17T10:00:00Z')
    expect(earliest(now).getTime() - now.getTime()).toBe(60_000)
  })
})
