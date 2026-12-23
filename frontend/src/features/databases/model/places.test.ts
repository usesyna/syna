import { describe, expect, it } from 'vitest'
import { groupPoints } from '../map/groupPoints'
import { parsePlace, placeLabel, placeText } from './places'

describe('places', () => {
  it('reads the name and the coordinates', () => {
    expect(parsePlace('Caffè (centro) (45.07000, 7.68000)')).toEqual({
      name: 'Caffè (centro)',
      lat: 45.07,
      lng: 7.68,
    })
    expect(parsePlace('Caffè (centro)')).toEqual({ name: 'Caffè (centro)', lat: null, lng: null })
    expect(parsePlace('Nowhere (91.0, 0.0)')?.lat).toBeNull()
    expect(parsePlace(' ')).toBeNull()
  })

  it('writes what it reads', () => {
    const text = placeText('Santiago', -33.45, -70.66)
    expect(text).toBe('Santiago (-33.45000, -70.66000)')
    expect(parsePlace(text)).toEqual({ name: 'Santiago', lat: -33.45, lng: -70.66 })
    expect(placeLabel(text)).toBe('Santiago')
    expect(placeLabel('(1.5, 2.5)')).toBe('1.5, 2.5')
  })

  it('joins the points too close to tell apart', () => {
    const point = (id: string, x: number, y: number) => ({ id, x, y })
    const groups = groupPoints([point('a', 0, 0), point('b', 10, 5), point('c', 200, 0)], 36)
    expect(groups.map((group) => group.map((item) => item.id))).toEqual([['a', 'b'], ['c']])
  })
})
