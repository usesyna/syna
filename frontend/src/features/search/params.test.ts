import { describe, expect, it } from 'vitest'
import {
  activeFilters,
  parseOperators,
  readSearch,
  toQuery,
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
  })

  it('leaves the word still being typed alone', () => {
    expect(parseOperators('okta kind:fact', false)).toEqual({ q: 'okta kind:fact', filters: {} })
    expect(parseOperators('okta kind:fact ', false)).toEqual({
      q: 'okta ',
      filters: { kind: 'fact' },
    })
  })
})
