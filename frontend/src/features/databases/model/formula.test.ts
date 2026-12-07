import { describe, expect, it } from 'vitest'
import { formulaCompletions, tokenAt } from './formula'

const LABELS = {
  property: 'Property',
  current: 'The item',
  index: 'The position',
  rowProperty: 'Related property',
}

describe('formula completion', () => {
  it('finds the word being typed', () => {
    expect(tokenAt('if(prop("Sta', 12)).toEqual({ kind: 'prop', text: 'Sta', start: 8 })
    expect(tokenAt('round(dat', 9)).toEqual({ kind: 'name', text: 'dat', start: 6 })
    expect(tokenAt('"some te', 8).kind).toBe('none')
  })

  it('completes property names inside prop()', () => {
    const completions = formulaCompletions(
      tokenAt('prop("st', 8),
      ['Status', 'Estimate', 'Due'],
      LABELS,
    )
    expect(completions.map((item) => item.label)).toEqual(['Status', 'Estimate'])
    expect(completions[0]!.insert).toBe('"Status")')
  })

  it('completes functions with their parentheses', () => {
    const [first] = formulaCompletions(tokenAt('dateB', 5), [], LABELS)
    expect(first).toMatchObject({ label: 'dateBetween', insert: 'dateBetween()', caretBack: 1 })
  })

  it('offers list functions as methods after a dot', () => {
    const source = 'prop("Tags").'
    const token = tokenAt(source, source.length)
    expect(token).toEqual({ kind: 'name', text: '', start: source.length, method: true })
    const labels = formulaCompletions(token, ['Tags'], LABELS).map((item) => item.label)
    expect(labels[0]).toBe('prop')
    expect(labels).toContain('map')
    expect(labels).not.toContain('now')
    const [join] = formulaCompletions(tokenAt('prop("Tags").jo', 15), [], LABELS)
    expect(join).toMatchObject({ label: 'join', insert: 'join()', caretBack: 1 })
  })

  it('offers methods after a number once a name follows the dot', () => {
    expect(tokenAt('2.ab', 4)).toEqual({ kind: 'name', text: 'ab', start: 2, method: true })
    expect(tokenAt('1 + 2.5.ro', 10)).toMatchObject({ text: 'ro', method: true })
    const labels = formulaCompletions(tokenAt('2.ab', 4), ['Absent'], LABELS).map(
      (item) => item.label,
    )
    expect(labels).toEqual(['abs'])
    // A decimal point, still being typed, or a name after a space: no method.
    expect(tokenAt('1 + 2.', 6).kind).toBe('none')
    expect(tokenAt('2. ab', 5)).toMatchObject({ text: 'ab' })
    expect(tokenAt('2. ab', 5).method).toBeUndefined()
  })

  it('completes current and index, and not this database inside current.prop()', () => {
    const labels = (source: string) =>
      formulaCompletions(tokenAt(source, source.length), [], LABELS).map((item) => item.label)
    const [current] = formulaCompletions(tokenAt('map(prop("Tasks"), cur', 22), [], LABELS)
    expect(current).toMatchObject({ label: 'current', insert: 'current', detail: 'The item' })
    expect(labels('prop("Tasks").filter(cur')).toEqual(['current'])
    expect(labels('sort([1, 2], ind')).toEqual(['index'])
    // Not where current is not set: outside, in the list argument, or after the call.
    expect(labels('cur')).toEqual([])
    expect(labels('map(cur')).toEqual([])
    expect(labels('map([1, 2], 1) + cur')).toEqual([])
    expect(labels('map([1, 2], [3, cur')).toEqual(['current'])
    expect(tokenAt('current.prop("Ho', 16).kind).toBe('none')
    expect(tokenAt('current. prop("Ho', 17).kind).toBe('none')
    expect(tokenAt('1 + 2.', 6).kind).toBe('none')
    expect(tokenAt('"a.', 3).kind).toBe('none')
    expect(tokenAt("'a, (b' + cur", 13)).toMatchObject({ kind: 'name', text: 'cur' })
    expect(tokenAt("'abc'.", 6)).toMatchObject({ kind: 'name', method: true })
    expect(tokenAt('prop("Tags"). jo', 16)).toMatchObject({ text: 'jo', method: true })
  })
})
