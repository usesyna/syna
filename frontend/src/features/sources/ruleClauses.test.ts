import { describe, expect, it } from 'vitest'
import { clausesOf, conditionsOf, moved, splitValues } from './ruleClauses'

describe('the clauses of a routing rule', () => {
  it('come in the order the sentence says them, empty ones left out', () => {
    expect(
      clausesOf({
        labels: ['ops'],
        item_types: [],
        authors: ['ada'],
        fields: { repository: ['syna-*'], channel: [] },
        text_contains: 'cache',
      }),
    ).toEqual([
      { kind: 'labels', values: ['ops'] },
      { kind: 'authors', values: ['ada'] },
      { kind: 'field', field: 'repository', values: ['syna-*'] },
      { kind: 'text', values: ['cache'] },
    ])
    expect(clausesOf({})).toEqual([])
  })

  it('are typed as lists of values', () => {
    expect(splitValues(' syna-*, infra ,, syna-* ')).toEqual(['syna-*', 'infra'])
    expect(conditionsOf('labels', 'ops, infra')).toEqual({ labels: ['ops', 'infra'] })
    expect(conditionsOf('field', 'syna-*', 'repository')).toEqual({
      fields: { repository: ['syna-*'] },
    })
    expect(conditionsOf('text', '  the cache ')).toEqual({ text_contains: 'the cache' })
  })

  it('say nothing until a value, and a valid field name, are given', () => {
    expect(conditionsOf('labels', ' , ')).toBeNull()
    expect(conditionsOf('field', 'x', 'a.b')).toBeNull()
    expect(conditionsOf('text', ' ')).toBeNull()
  })
})

describe('moving a rule', () => {
  it('swaps it with its neighbour, and stops at either end', () => {
    expect(moved(['a', 'b', 'c'], 1, -1)).toEqual(['b', 'a', 'c'])
    expect(moved(['a', 'b', 'c'], 1, 1)).toEqual(['a', 'c', 'b'])
    expect(moved(['a', 'b'], 0, -1)).toBeNull()
    expect(moved(['a', 'b'], 1, 1)).toBeNull()
  })
})
