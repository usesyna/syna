import { describe, expect, it } from 'vitest'
import type { Level } from '@/api/hooks'
import { placements, readersOf } from './levels'

const level = (rank: number, name = `L${rank}`): Level => ({
  id: `id-${rank}`,
  name,
  rank,
  color: '#000000',
})

describe('placements', () => {
  it('offers the top and every gap, never moving a level', () => {
    const result = placements([level(0), level(10), level(11), level(20)])
    expect(result.map((item) => [item.kind, item.rank])).toEqual([
      ['top', 30],
      ['between', 15],
      ['between', 5],
    ])
  })

  it('offers the bottom when the lowest level is above zero', () => {
    expect(placements([level(4)]).map((item) => item.rank)).toEqual([14, 2])
    expect(placements([level(1)]).map((item) => item.rank)).toEqual([11, 0])
  })

  it('offers nothing without levels', () => {
    expect(placements([])).toEqual([])
  })
})

describe('readersOf', () => {
  it('counts active members with enough clearance', () => {
    const members = [
      { clearance_rank: 2147483647, status: 'active' },
      { clearance_rank: 10, status: 'active' },
      { clearance_rank: 30, status: 'suspended' },
    ]
    expect(readersOf(10, members)).toBe(2)
    expect(readersOf(20, members)).toBe(1)
  })
})
