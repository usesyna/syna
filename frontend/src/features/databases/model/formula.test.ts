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

  it('completes current and index, and not this database inside current.prop()', () => {
    const [current] = formulaCompletions(tokenAt('map(prop("Tasks"), cur', 22), [], LABELS)
    expect(current).toMatchObject({ label: 'current', insert: 'current', detail: 'The item' })
    expect(tokenAt('current.prop("Ho', 16).kind).toBe('none')
    expect(tokenAt('1 + 2.', 6).kind).toBe('none')
    expect(tokenAt('"a.', 3).kind).toBe('none')
  })
})
