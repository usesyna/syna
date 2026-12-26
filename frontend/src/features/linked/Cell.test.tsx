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
