import { describe, expect, it } from 'vitest'
import { formulaCompletions, tokenAt } from './formula'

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
      'Property',
    )
    expect(completions.map((item) => item.label)).toEqual(['Status', 'Estimate'])
    expect(completions[0]!.insert).toBe('"Status")')
  })

  it('completes functions with their parentheses', () => {
    const [first] = formulaCompletions(tokenAt('dateB', 5), [], 'Property')
    expect(first).toMatchObject({ label: 'dateBetween', insert: 'dateBetween()', caretBack: 1 })
  })
})
