import { expect, it } from 'vitest'
import { ROLLUP_FUNCTIONS, rollupFunctionsFor } from './types'

it('offers rollups compatible with the related property', () => {
  const common = rollupFunctionsFor('text')
  expect(common).toEqual([
    'count',
    'count_values',
    'count_unique',
    'count_empty',
    'count_not_empty',
    'percent_empty',
    'percent_not_empty',
    'show_original',
    'show_unique',
  ])
  const specific = (type: Parameters<typeof rollupFunctionsFor>[0]) =>
    rollupFunctionsFor(type).filter((fn) => !common.includes(fn))
  expect(specific('number')).toEqual(['sum', 'average', 'median', 'range', 'min', 'max'])
  for (const type of ['date', 'created_time', 'last_edited_time'] as const) {
    expect(specific(type)).toEqual(['min', 'max', 'earliest', 'latest', 'date_range'])
  }
  expect(specific('checkbox')).toEqual([
    'count_checked',
    'count_unchecked',
    'percent_checked',
    'percent_unchecked',
  ])
  expect(rollupFunctionsFor('formula')).toEqual(ROLLUP_FUNCTIONS)
  expect(rollupFunctionsFor('rollup')).toEqual(ROLLUP_FUNCTIONS)
  expect(rollupFunctionsFor(undefined)).toEqual([])
})
