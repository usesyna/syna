import { expect, it } from 'vitest'
import { partOfDay } from './greeting'

it('greets by the hour of the day', () => {
  const at = (hour: number) => partOfDay(new Date(2026, 11, 2, hour, 30))
  expect([at(4), at(5), at(11), at(12), at(17), at(18), at(23)]).toEqual([
    'evening',
    'morning',
    'morning',
    'afternoon',
    'afternoon',
    'evening',
    'evening',
  ])
})
