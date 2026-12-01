import { describe, expect, it } from 'vitest'
import {
  activeFilters,
  operatorAt,
  parseOperators,
  readSearch,
  savedSearch,
  searchParamsFor,
  searchesAll,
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

  it('reads any workspace or project as where to search', () => {
    const state = readSearch(new URLSearchParams('q=a&workspace=w2&project=p2'))
    expect(state).toMatchObject({ all: false, workspace: 'w2', project: 'p2' })
    expect(writeSearch(new URLSearchParams(), state).toString()).toBe('q=a&project=p2&workspace=w2')
  })

  it('lists and clears the active filters, keeping the query and the scope', () => {
    const state = readSearch(new URLSearchParams('q=a&workspace=w2&project=p&verified=1'))
    expect(activeFilters(state)).toEqual(['verified'])
    expect(withoutFilters(state)).toEqual({
      q: 'a',
      all: false,
      workspace: 'w2',
      project: 'p',
      verified: false,
    })
  })

  it('searches every workspace by default when the sidebar shows them all', () => {
    const plain = readSearch(new URLSearchParams('q=okta'))
    expect(searchesAll(plain, true)).toBe(true)
    expect(searchesAll(plain, false)).toBe(false)
    const named = readSearch(new URLSearchParams('q=okta&workspace=w1'))
    expect(searchesAll(named, true)).toBe(false)
  })

  it('builds the request for where the search looks', () => {
    const now = Date.parse('2026-11-17T10:42:00Z')
    const state = readSearch(new URLSearchParams('q=okta&date=week'))
    expect(toQuery(readSearch(new URLSearchParams('q=%20%20')), {})).toBeNull()
    expect(toQuery(state, { workspace_id: 'w1' }, now)).toEqual({
      q: 'okta',
      workspace_id: ['w1'],
      project_id: undefined,
      kind: undefined,
      source_type: undefined,
      since: '2026-11-10T10:00:00.000Z',
      verified: undefined,
    })
    // A project is searched with its own workspace, which chooses the model.
    expect(toQuery(state, { workspace_id: 'w2', project_id: 'p2' })).toMatchObject({
      workspace_id: ['w2'],
      project_id: ['p2'],
    })
    expect(toQuery(state, {})?.workspace_id).toBeUndefined()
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
    // A source the filter does not offer is a word to search for, not an empty filter.
    expect(parseOperators('okta source:nope')).toEqual({ q: 'okta source:nope', filters: {} })
  })

  it('offers the values that complete the operator at the caret', () => {
    expect(operatorAt('okta kind:', 10)).toEqual({
      name: 'kind',
      values: ['page', 'source', 'fact'],
      start: 5,
      end: 10,
    })
    expect(operatorAt('date:m okta', 6)).toEqual({
      name: 'date',
      values: ['month'],
      start: 0,
      end: 6,
    })
    expect(operatorAt('source:JI', 9)?.values).toEqual(['jira'])
    // Nothing to offer: no colon yet, a complete value, an unknown name or another word.
    expect(operatorAt('kind', 4)).toBeNull()
    expect(operatorAt('kind:fact', 9)).toBeNull()
    expect(operatorAt('tag:', 4)).toBeNull()
    expect(operatorAt('kind: okta', 10)).toBeNull()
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
