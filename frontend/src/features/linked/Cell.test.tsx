import { render } from '@testing-library/react'
import { beforeEach, expect, it } from 'vitest'
import i18n from '@/i18n'
import type { LinkedProperty, LinkedRow } from './api'
import { draftOf } from './cells'
import { Cell } from './LinkedDatabase'

const ANN = '5b0c7f0e-1111-4222-8333-444455556666'
const property = (type: string, more: object = {}) =>
  ({
    id: 'p',
    name: 'p',
    type,
    options: [],
    number_format: 'number',
    ...more,
  }) as unknown as LinkedProperty
const row = (cell: object) =>
  ({ id: 'r', cells: { p: cell }, people: { [ANN]: 'Ann' } }) as unknown as LinkedRow
const shown = (prop: LinkedProperty, cell: object) =>
  render(<Cell property={prop} row={row(cell)} />).container.textContent

beforeEach(() => i18n.changeLanguage('en'))

it('names people only where a property holds people', () => {
  expect(shown(property('person'), { names: [ANN] })).toBe('Ann')
  expect(shown(property('created_by'), { text: ANN })).toBe('Ann')
  expect(shown(property('text'), { text: ANN })).toBe(ANN)
  expect(draftOf(property('text'), row({ text: ANN }))).toBe(ANN)
})

it('shows a number with the format and the decimals of its property', () => {
  const number = (more: object, value: number) => shown(property('number', more), { number: value })
  expect(number({ number_format: 'euro', precision: 2 }, 1250)).toBe('€1,250.00')
  expect(number({ number_format: 'percent' }, 12.5)).toBe('12.5%')
  expect(number({}, 0.00004)).toBe('0.00004')
  expect(number({ precision: 1 }, 2.25)).toBe('2.3')
})
