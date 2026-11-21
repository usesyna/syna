import { describe, expect, it } from 'vitest'
import { groupHistory, historyDateLabel, shortWhen } from './days'

const now = new Date(2026, 10, 17, 9, 30)
const at = (day: number, hour: number) => new Date(2026, 10, day, hour).toISOString()
describe('groupHistory', () => {
  it('groups recent days and rolls older dates into their month', () => {
    const items = [at(17, 8), at(17, 1), at(16, 23), at(12, 10), at(10, 10), at(1, 10), at(0, 10)]
    const groups = groupHistory(items, (item) => item, now)
    expect(groups.map((group) => [group.daysAgo, group.items.length])).toEqual([
      [0, 2],
      [1, 1],
      [5, 1],
      [7, 2],
      [17, 1],
    ])
  })

  it('localizes dates and older month headings', () => {
    const [today, yesterday, week, older] = groupHistory(
      [at(17, 8), at(16, 8), at(12, 8), at(0, 8)],
      (item) => item,
      now,
    )
    expect(historyDateLabel(today!, 'en', 'Today', now)).toBe('Today')
    expect(historyDateLabel(yesterday!, 'en', 'Today', now)).toBe('Monday, November 16')
    expect(historyDateLabel(week!, 'it', 'Oggi', now)).toBe('Giovedì 12 novembre')
    expect(historyDateLabel(older!, 'it', 'Oggi', now)).toBe('Ottobre')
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
