import { describe, expect, it } from 'vitest'
import type { Property, Row } from '../model/types'
import { arrowsBetween, dependencyOf } from './dependencies'

const waits = {
  id: 'waits',
  type: 'relation',
  config: { dependency: 'overlap', dependency_date: 'when' },
} as unknown as Property
const row = (id: string, ...ids: string[]) =>
  ({ id, values: { waits: ids.map((item) => ({ id: item, title: item })) } }) as unknown as Row
const places: Record<string, { left: number; right: number }> = {
  a: { left: 0, right: 40 },
  b: { left: 100, right: 140 },
  c: { left: 20, right: 60 },
}
const placeOf = (item: Row) => places[item.id] ?? null

describe('the arrows of a timeline', () => {
  it('finds the relation that is a dependency', () => {
    const plain = { ...waits, id: 'plain', config: {} } as Property
    expect(dependencyOf([plain, waits])).toBe(waits)
    expect(dependencyOf([plain])).toBeUndefined()
  })

  it('go from the end of a row to the start of the one that waits, and say when it is late', () => {
    const arrows = arrowsBetween(
      [row('a'), row('b', 'a', 'elsewhere'), row('c', 'b')],
      waits,
      placeOf,
      { first: 0, last: 2 },
      36,
    )
    expect(arrows.map((arrow) => [arrow.key, arrow.late])).toEqual([
      ['a-b', false],
      ['b-c', true],
    ])
    expect(arrows[0]!.path).toBe('M40 18H48V54H99')
  })

  it('are left out when neither row is on screen', () => {
    const rows = [row('a'), row('b', 'a'), row('c')]
    expect(arrowsBetween(rows, waits, placeOf, { first: 2, last: 2 }, 36)).toEqual([])
  })
})
