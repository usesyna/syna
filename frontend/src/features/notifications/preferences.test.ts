import { describe, expect, it } from 'vitest'
import {
  activePause,
  delayChoices,
  overnight,
  pausePresets,
  quietChange,
  timeZones,
  toClock,
} from './preferences'

describe('quiet hours', () => {
  it('is saved as both ends or as none', () => {
    expect(quietChange('22:00', '08:00')).toEqual({
      change: { quiet_from: '22:00', quiet_until: '08:00' },
    })
    expect(quietChange('', '')).toEqual({ change: { quiet_from: null, quiet_until: null } })
  })

  it('refuses a missing end, an empty span and a bad time', () => {
    expect(quietChange('22:00', '')).toEqual({ problem: 'incomplete' })
    expect(quietChange('09:00', '09:00')).toEqual({ problem: 'same' })
    expect(quietChange('25:00', '08:00')).toEqual({ problem: 'invalid' })
  })

  it('reads the server clock and knows an overnight span', () => {
    expect(toClock('22:00:00')).toBe('22:00')
    expect(toClock(null)).toBe('')
    expect(overnight('22:00', '08:00')).toBe(true)
    expect(overnight('09:00', '17:00')).toBe(false)
  })
})

describe('pause', () => {
  const now = new Date(2026, 10, 17, 14, 30)

  it('offers an hour, tomorrow morning and next week', () => {
    const [hour, tomorrow, week] = pausePresets(now)
    expect(hour!.until.getTime()).toBe(now.getTime() + 3_600_000)
    expect(tomorrow!.until).toEqual(new Date(2026, 10, 18, 9, 0))
    expect(week!.until).toEqual(new Date(2026, 10, 24, 9, 0))
  })

  it('only counts a pause that has not ended', () => {
    expect(activePause({ paused_until: null }, now)).toBeNull()
    expect(
      activePause({ paused_until: new Date(now.getTime() - 1000).toISOString() }, now),
    ).toBeNull()
    expect(
      activePause({ paused_until: new Date(now.getTime() + 1000).toISOString() }, now),
    ).not.toBeNull()
  })
})

describe('choices', () => {
  it('keeps an unusual e-mail delay in the list, in order', () => {
    expect(delayChoices(15)).toEqual([5, 15, 30, 60, 180])
    expect(delayChoices(45)).toEqual([5, 15, 30, 45, 60, 180])
  })

  it('always lists the time zone in use', () => {
    expect(timeZones('Mars/Olympus')[0]).toBe('Mars/Olympus')
  })
})
