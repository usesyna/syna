import { describe, expect, it } from 'vitest'
import { dayLabel, groupByDay, shortWhen } from './days'

const now = new Date(2026, 10, 17, 9, 30)
const at = (day: number, hour: number) => new Date(2026, 10, day, hour).toISOString()
const words = { today: 'Today', yesterday: 'Yesterday' }

describe('groupByDay', () => {
  it('keeps the order and starts a group on each new day', () => {
    const items = [at(17, 8), at(17, 1), at(16, 23), at(12, 10), at(1, 10)]
    const groups = groupByDay(items, (item) => item, now)
    expect(groups.map((group) => [group.daysAgo, group.items.length])).toEqual([
      [0, 2],
      [1, 1],
      [5, 1],
      [16, 1],
    ])
  })

  it('names today, yesterday, the weekday within a week, then the date', () => {
    const [today, yesterday, week, older] = groupByDay(
      [at(17, 8), at(16, 8), at(12, 8), at(1, 8)],
      (item) => item,
      now,
    )
    expect(dayLabel(today!, 'en', words)).toBe('Today')
    expect(dayLabel(yesterday!, 'en', words)).toBe('Yesterday')
    expect(dayLabel(week!, 'en', words)).toBe('Thursday')
    expect(dayLabel(week!, 'it', words)).toBe('Giovedì')
    expect(dayLabel(older!, 'en', words)).toMatch(/November 1/)
  })
})

describe('shortWhen', () => {
  it('says the time today, the weekday within a week, then the short date', () => {
    const today = new Date(2026, 10, 17, 9, 41)
    expect(shortWhen({ daysAgo: 0 }, today, 'en-GB')).toBe('09:41')
    expect(shortWhen({ daysAgo: 5 }, new Date(2026, 10, 12), 'en')).toBe('Thu')
    expect(shortWhen({ daysAgo: 5 }, new Date(2026, 10, 12), 'it')).toBe('gio')
    expect(shortWhen({ daysAgo: 16 }, new Date(2026, 10, 1), 'en-GB')).toMatch(/^1 Nov/)
  })
})
