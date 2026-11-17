import { describe, expect, it } from 'vitest'
import { hasFilters, kindQuery, readFilters, writeFilters } from './filters'

describe('memory filters in the URL', () => {
  it('round-trips every filter and keeps other params', () => {
    const filters = {
      project: 'atlas',
      kind: 'fact' as const,
      source: 'jira',
      level: 20,
      verified: false,
      mine: true,
      q: 'keys',
    }
    const params = writeFilters(new URLSearchParams('item=abc'), filters)
    expect(params.get('item')).toBe('abc')
    expect(readFilters(params)).toEqual(filters)
  })

  it('ignores values it does not know', () => {
    expect(readFilters(new URLSearchParams('kind=nope&level=high&verified=maybe'))).toEqual({
      project: undefined,
      kind: undefined,
      source: undefined,
      level: undefined,
      verified: undefined,
      mine: undefined,
      q: undefined,
    })
  })

  it('removes cleared filters', () => {
    const params = writeFilters(new URLSearchParams('kind=fact&q=x'), {})
    expect(params.toString()).toBe('')
    expect(hasFilters(readFilters(params))).toBe(false)
  })

  it('asks for notes as hand-written source items', () => {
    expect(kindQuery('note')).toEqual({ kind: 'source', item_type: 'note' })
    expect(kindQuery('fact')).toEqual({ kind: 'fact' })
    expect(kindQuery(undefined)).toEqual({})
  })
})
