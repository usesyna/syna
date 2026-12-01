import { describe, expect, it } from 'vitest'
import {
  activeFilters,
  parseOperators,
  readSearch,
  savedSearch,
  searchParamsFor,
  toQuery,
  withOperators,
  withoutFilters,
  writeSearch,
} from './params'

describe('search params', () => {
  it('reads and writes the URL, ignoring unknown values', () => {
    const state = readSearch(
      new URLSearchParams('q=okta&kind=fact&date=month&verified=1&source=jira&kind2=x&date=never'),
    )
    expect(state).toEqual({
      q: 'okta',
      all: false,
      kind: 'fact',
      source: 'jira',
      project: undefined,
      workspace: undefined,
      date: 'month',
      verified: true,
    })
    expect(readSearch(new URLSearchParams('kind=note')).kind).toBeUndefined()
    const written = writeSearch(new URLSearchParams('item=1'), { ...state, kind: undefined })
    expect(written.toString()).toBe('item=1&q=okta&source=jira&date=month&verified=1')
  })

  it('keeps a workspace filter only when searching every workspace', () => {
    expect(readSearch(new URLSearchParams('workspace=w2')).workspace).toBeUndefined()
    expect(readSearch(new URLSearchParams('scope=all&workspace=w2')).workspace).toBe('w2')
  })

  it('lists and clears the active filters, keeping the query and the scope', () => {
    const state = readSearch(new URLSearchParams('q=a&scope=all&project=p&verified=1'))
    expect(activeFilters(state)).toEqual(['project', 'verified'])
    expect(withoutFilters(state)).toEqual({ q: 'a', all: true, verified: false })
  })

  it('builds the request: the current workspace unless every one is searched', () => {
    const now = Date.parse('2026-11-17T10:42:00Z')
    expect(toQuery(readSearch(new URLSearchParams('q=%20%20')), 'w1')).toBeNull()
    expect(toQuery(readSearch(new URLSearchParams('q=okta&date=week')), 'w1', now)).toEqual({
      q: 'okta',
      workspace_id: ['w1'],
      project_id: undefined,
      kind: undefined,
      source_type: undefined,
      since: '2026-11-10T10:00:00.000Z',
      verified: undefined,
    })
    expect(toQuery(readSearch(new URLSearchParams('q=okta&scope=all')), 'w1')?.workspace_id).toBe(
      undefined,
    )
  })
})

describe('typed operators', () => {
  it('turns operators into filters and leaves the rest of the text', () => {
    expect(parseOperators('okta kind:fact source:Jira date:month verified:yes login')).toEqual({
      q: 'okta login',
      filters: { kind: 'fact', source: 'jira', date: 'month', verified: true },
    })
  })

  it('keeps unknown names and values in the text', () => {
    expect(parseOperators('kind:note date:never verified:no tag:x')).toEqual({
      q: 'kind:note date:never verified:no tag:x',
      filters: {},
    })
    expect(parseOperators('okta source:jira, source:9x')).toEqual({
      q: 'okta source:jira, source:9x',
      filters: {},
    })
  })

  it('leaves the word still being typed alone', () => {
    expect(parseOperators('okta kind:fact', false)).toEqual({ q: 'okta kind:fact', filters: {} })
    expect(parseOperators('okta kind:fact ', false)).toEqual({
      q: 'okta ',
      filters: { kind: 'fact' },
    })
  })

  it('leaves operators inside quoted phrases alone', () => {
    expect(parseOperators('"the kind:fact label" kind:fact')).toEqual({
      q: '"the kind:fact label"',
      filters: { kind: 'fact' },
    })
    expect(parseOperators('"open kind:fact')).toEqual({ q: '"open kind:fact', filters: {} })
  })

  it('keeps repeated spaces when no operator is taken', () => {
    expect(parseOperators('release  train').q).toBe('release  train')
    expect(parseOperators('release  train kind:fact  now').q).toBe('release  train now')
  })

  it('leaves the word at the caret alone, wherever it is', () => {
    const text = 'source:j okta'
    expect(parseOperators(text, false, 8)).toEqual({ q: text, filters: {} })
    expect(parseOperators('source:jira okta kind:fact', false, 11)).toEqual({
      q: 'source:jira okta',
      filters: { kind: 'fact' },
    })
  })

  it('parses a long paste in linear time', () => {
    const text = 'kind:fact ' + 'word '.repeat(20_000)
    const start = performance.now()
    expect(parseOperators(text).filters).toEqual({ kind: 'fact' })
    expect(performance.now() - start).toBeLessThan(500)
  })
})

describe('operators written back', () => {
  it('writes the filters a search can type after its query', () => {
    const state = readSearch(
      new URLSearchParams('q=okta&kind=fact&source=jira&date=month&verified=1&project=p1'),
    )
    expect(withOperators(state)).toBe('kind:fact source:jira date:month verified:yes okta')
    expect(withOperators({ ...state, q: 'okta kind:page' })).toBe(
      'kind:fact source:jira date:month verified:yes okta',
    )
    const open = { ...state, q: '"release' }
    expect(parseOperators(withOperators(open))).toEqual({
      q: '"release',
      filters: { kind: 'fact', source: 'jira', date: 'month', verified: true },
    })
    expect(parseOperators(withOperators(state)).filters).toEqual({
      kind: 'fact',
      source: 'jira',
      date: 'month',
      verified: true,
    })
  })

  it('saves typed text the way the search screen saves it', () => {
    expect(savedSearch('okta kind:fact')).toBe('kind:fact okta')
    expect(savedSearch('kind:fact')).toBe('')
  })

  it('turns typed text into the params of the search screen', () => {
    expect(searchParamsFor('okta kind:fact').toString()).toBe('q=okta&kind=fact')
    expect(searchParamsFor('').toString()).toBe('')
  })
})
