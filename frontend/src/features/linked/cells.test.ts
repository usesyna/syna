import { describe, expect, it } from 'vitest'
import type { LinkedProperty, LinkedRow } from './api'
import { changesOf, draftOf, editableHere } from './cells'

const property = (id: string, type: string, editable = true) =>
  ({ id, type, name: id, editable, options: [] }) as unknown as LinkedProperty
const row = (cells: Record<string, object>) =>
  ({ id: 'r', title: 'Plot 1', version: 3, cells }) as unknown as LinkedRow

describe('changesOf', () => {
  const properties = [
    property('title', 'title'),
    property('size', 'number'),
    property('when', 'date'),
  ]
  const plot = row({ size: { number: 4 }, when: { start: '2027-03-01' } })

  it('sends only what the person changed', () => {
    expect(changesOf(properties, plot, { title: 'Plot 1', size: '4', when: '2027-04-01' })).toEqual(
      {
        values: { when: { start: '2027-04-01', end: null } },
      },
    )
    expect(changesOf(properties, plot, { title: ' Beans ' })).toEqual({
      title: 'Beans',
      values: {},
    })
  })

  it('reads a decimal comma, empties a field, and refuses what is not a number', () => {
    expect(changesOf(properties, plot, { size: '2,5' })).toEqual({ values: { size: 2.5 } })
    expect(changesOf(properties, plot, { size: '' })).toEqual({ values: { size: null } })
    expect(changesOf(properties, plot, { size: 'many' })).toEqual({ wrong: 'size' })
  })
})

it('leaves a date with a time or an end to its own server', () => {
  const when = property('when', 'date')
  expect(editableHere(when, row({ when: { start: '2027-03-01' } }))).toBe(true)
  expect(editableHere(when, row({}))).toBe(true)
  expect(editableHere(when, row({ when: { start: '2027-03-01T10:00:00Z' } }))).toBe(false)
  expect(editableHere(when, row({ when: { start: '2027-03-01', end: '2027-03-04' } }))).toBe(false)
  expect(editableHere(property('sum', 'number', false), row({}))).toBe(false)
  expect(draftOf(property('done', 'checkbox'), row({}))).toBe(false)
})
