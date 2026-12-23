import { describe, expect, it } from 'vitest'
import { daySpan, leafFits, withOperator } from './filters'
import { dateGroupName, groupKeys, groupValue, newRowInGroup } from './groups'
import type { Property, PropertyType } from './types'

const prop = (type: PropertyType) => ({ id: 'p', name: 'P', type, config: {} }) as Property
const to = (key: string | null) => ({ key, count: 0, hidden: false, relation: null })

describe('groups made of values', () => {
  it('put a row where its cell says', () => {
    expect([...groupKeys({ start: '2026-12-23', end: null }, 'month')]).toEqual(['2026-12'])
    expect([...groupKeys({ start: '2026-12-27', end: null }, 'week')]).toEqual(['2026-12-21'])
    expect([...groupKeys({ start: '2027-01-01', end: null }, 'year')]).toEqual(['2027'])
    expect([...groupKeys(null, 'day')]).toEqual([null])
    expect([...groupKeys(false)]).toEqual(['false'])
    expect([...groupKeys(2.5)]).toEqual(['2.5'])
    expect([...groupKeys('  Turin ')]).toEqual(['Turin'])
    expect([...groupKeys([{ id: 'a' }, { id: 'b' }])]).toEqual(['a', 'b'])
  })

  it('give a new row the value of the group it is added to', () => {
    expect(newRowInGroup(prop('date'), '2026-12')).toEqual({
      p: { start: '2026-12-01', end: null },
    })
    expect(newRowInGroup(prop('checkbox'), 'true')).toEqual({ p: true })
    expect(newRowInGroup(prop('number'), '10')).toEqual({ p: 10 })
    expect(newRowInGroup(prop('select'), 'x')).toEqual({ p: 'x' })
    expect(newRowInGroup(prop('created_time'), '2026-12')).toEqual({})
    expect(newRowInGroup(prop('person'), null)).toEqual({})
  })

  it('leave a row where no value can move it', () => {
    expect(groupValue(prop('created_time'), null, '2026-11', to('2026-12'))).toBeUndefined()
    expect(groupValue(prop('text'), 'a', 'a', to('x'.repeat(64)))).toBeUndefined()
    expect(groupValue(prop('date'), null, '2026-11', to(null))).toBeNull()
    expect(groupValue(prop('multi_select'), ['a', 'b'], 'a', to('c'))).toEqual(['b', 'c'])
  })

  it('name their dates in the language of the reader', () => {
    expect(dateGroupName('2026-12', 'month', 'it-IT')).toBe('Dicembre 2026')
    expect(dateGroupName('2026', 'year', 'it-IT')).toBe('2026')
    expect(dateGroupName('2026-12-21', 'week', 'en-US')).toMatch(/Dec 21.*27, 2026/)
  })
})

describe('a condition on a period', () => {
  it('takes a period or a number of days, never a date', () => {
    const leaf = (value: unknown) => ({ property: 'p', operator: 'is_within', value })
    expect(leafFits(prop('date'), leaf('this_week'))).toBe(true)
    expect(leafFits(prop('date'), leaf('past_30_days'))).toBe(true)
    expect(leafFits(prop('date'), leaf('today'))).toBe(false)
    expect(daySpan('next_7_days')).toEqual({ side: 'next', days: 7 })
    const day = { property: 'p', operator: 'equals', value: 'today' }
    expect(withOperator(prop('date'), day, 'is_within').value).toBe('this_week')
    expect(withOperator(prop('date'), leaf('this_week'), 'equals').value).toBe('today')
    expect(withOperator(prop('date'), leaf('this_week'), 'between').value).toEqual([
      'today',
      'today',
    ])
  })
})
