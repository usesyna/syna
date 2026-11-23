import { describe, expect, it } from 'vitest'
import {
  calculationsFor,
  groupResults,
  isCalculation,
  showCalculation,
  usableCalculations,
  withCalculation,
} from './calculations'
import type { CalculationResult } from './calculations'
import type { Property } from './types'

const result = (over: Partial<CalculationResult>): CalculationResult => ({
  property: 'p',
  function: 'sum',
  value: null,
  error: null,
  code: null,
  ...over,
})
const money = { type: 'number', config: { format: 'dollar', precision: 2 } } as const

describe('the functions a column offers', () => {
  it('fit its type', () => {
    expect(calculationsFor('text')).toEqual([
      'count',
      'count_values',
      'count_unique',
      'count_empty',
      'percent_empty',
      'percent_not_empty',
    ])
    expect(calculationsFor('number')).toContain('sum')
    expect(calculationsFor('number')).not.toContain('earliest')
    expect(calculationsFor('date')).toEqual(expect.arrayContaining(['earliest', 'latest', 'range']))
    expect(calculationsFor('date')).not.toContain('sum')
    expect(calculationsFor('formula')).toEqual(expect.arrayContaining(['sum', 'earliest']))
  })

  it('leave out what a retyped or deleted column cannot do', () => {
    const props = [
      { id: 'a', name: 'A', type: 'text', config: {}, deleted_at: null },
      { id: 'b', name: 'B', type: 'number', config: {}, deleted_at: null },
    ] as Property[]
    expect(isCalculation('text', 'sum')).toBe(false)
    expect(usableCalculations({ a: 'sum', b: 'sum', gone: 'count' }, props)).toEqual({ b: 'sum' })
  })

  it('are chosen and removed without touching the others', () => {
    expect(withCalculation({ a: 'count' }, 'b', 'sum')).toEqual({ a: 'count', b: 'sum' })
    expect(withCalculation({ a: 'count', b: 'sum' }, 'a', 'none')).toEqual({ b: 'sum' })
  })
})

describe('the values shown', () => {
  it('format numbers like the column', () => {
    expect(showCalculation(result({ value: 1234.5 }), money, 'en-US')).toEqual({
      kind: 'value',
      text: '$1,234.50',
    })
    expect(showCalculation(result({ value: 1234.5 }), money, 'it-IT')).toMatchObject({
      kind: 'value',
    })
  })

  it('round an average of a plain number to two decimals', () => {
    const plain = { type: 'number', config: {} } as const
    expect(showCalculation(result({ function: 'average', value: 10 / 3 }), plain, 'en-US')).toEqual(
      { kind: 'value', text: '3.33' },
    )
  })

  it('show counts as plain numbers and percentages with a sign', () => {
    const text = { type: 'text', config: {} } as const
    expect(showCalculation(result({ function: 'count', value: 12345 }), text, 'en-US')).toEqual({
      kind: 'value',
      text: '12,345',
    })
    expect(
      showCalculation(result({ function: 'percent_empty', value: 33.33 }), text, 'en-US'),
    ).toEqual({ kind: 'value', text: '33.3%' })
  })

  it('show dates as the column does and a date range in days', () => {
    const date = { type: 'date', config: { date_format: 'iso' } } as const
    expect(
      showCalculation(result({ function: 'earliest', value: '2026-03-04' }), date, 'en-US'),
    ).toEqual({ kind: 'value', text: '2026-03-04' })
    expect(showCalculation(result({ function: 'range', value: 12 }), date, 'en-US')).toMatchObject({
      unit: 'days',
    })
  })

  it('say too large calmly, never a partial number', () => {
    expect(
      showCalculation(
        result({ value: 7, error: 'Too large to compute', code: 'too_large' }),
        money,
        'en-US',
      ),
    ).toEqual({ kind: 'too_large' })
  })

  it('show nothing for what does not apply or has no value', () => {
    expect(
      showCalculation(result({ error: 'Not applicable', code: 'not_applicable' }), money, 'en-US'),
    ).toEqual({ kind: 'none' })
    expect(showCalculation(result({ value: null }), money, 'en-US')).toEqual({ kind: 'none' })
  })
})

describe('the results of a group', () => {
  it('are found by its key, the empty group included', () => {
    const calculations = {
      total: 3,
      results: [],
      filter_revision: null,
      groups: [
        { key: 'a', count: 1, hidden: false, relation: null, results: [result({ value: 1 })] },
        { key: null, count: 2, hidden: false, relation: null, results: [result({ value: 2 })] },
      ],
    }
    expect(groupResults(calculations, null)?.[0]?.value).toBe(2)
    expect(groupResults(calculations, 'zzz')).toBeUndefined()
    expect(groupResults(undefined, 'a')).toBeUndefined()
  })
})
