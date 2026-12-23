import { describe, expect, it } from 'vitest'
import {
  countLeaves,
  defaultLeaf,
  lacksThisPage,
  leafFits,
  quickFilter,
  toApiFilter,
  valueKind,
  THIS_PAGE,
  valuesForFilter,
  withOperator,
} from './filters'
import type { Property } from './types'

const status: Property = {
  id: 's',
  name: 'Status',
  type: 'status',
  config: { options: [{ id: 'done', name: 'Done', color: 'green', group: 'complete' }] },
  deleted_at: null,
}
const due: Property = { id: 'd', name: 'Due', type: 'date', config: {}, deleted_at: null }
const owner: Property = { id: 'o', name: 'Owner', type: 'person', config: {}, deleted_at: null }
const done: Property = { id: 'c', name: 'Done', type: 'checkbox', config: {}, deleted_at: null }
const name: Property = { id: 'title', name: 'Name', type: 'title', config: {}, deleted_at: null }
const subpages: Property = {
  id: 'p',
  name: 'Sub-pages',
  type: 'sub_pages',
  config: {},
  deleted_at: null,
}

describe('the filter model', () => {
  it('starts a condition with a sensible operator and value', () => {
    expect(defaultLeaf(status)).toEqual({ property: 's', operator: 'equals' })
    expect(defaultLeaf(owner)).toEqual({ property: 'o', operator: 'contains', value: 'me' })
    expect(defaultLeaf(due)).toEqual({ property: 'd', operator: 'equals', value: 'today' })
    expect(defaultLeaf(done)).toEqual({ property: 'c', operator: 'equals', value: true })
  })

  it('knows what each operator compares with', () => {
    expect(valueKind('status', 'is_any_of')).toBe('options')
    expect(valueKind('date', 'between')).toBe('dateRange')
    expect(valueKind('text', 'is_empty')).toBe('none')
    expect(valueKind('created_by', 'equals')).toBe('person')
  })

  it('filters sub-pages by whether there are any readable children', () => {
    const hasPages = { property: 'p', operator: 'is_not_empty' }
    expect(defaultLeaf(subpages)).toEqual(hasPages)
    expect(valueKind('sub_pages', hasPages.operator)).toBe('none')
    expect(quickFilter(subpages, [{ id: 'a' }])).toEqual(hasPages)
    expect(quickFilter(subpages, [])).toEqual({ property: 'p', operator: 'is_empty' })
  })

  it('filters a page property by a page it links to', () => {
    const docs: Property = { id: 'g', name: 'Docs', type: 'page', config: {}, deleted_at: null }
    const id = '0b7a1c4e-2f5d-4a8b-9c3e-1d2f3a4b5c6d'
    expect(valueKind('page', 'contains')).toBe('page')
    expect(leafFits(docs, { property: 'g', operator: 'contains', value: id })).toBe(true)
    expect(leafFits(docs, { property: 'g', operator: 'contains', value: 'Spec' })).toBe(false)
    expect(quickFilter(docs, [{ id, title: 'Spec', icon: null }], true)).toEqual({
      property: 'g',
      operator: 'does_not_contain',
      value: id,
    })
  })

  it('keeps the value when the operator changes to a compatible one', () => {
    expect(
      withOperator(status, { property: 's', operator: 'equals', value: 'done' }, 'is_any_of'),
    ).toEqual({
      property: 's',
      operator: 'is_any_of',
      value: ['done'],
    })
    expect(
      withOperator(due, { property: 'd', operator: 'equals', value: 'today' }, 'between'),
    ).toEqual({
      property: 'd',
      operator: 'between',
      value: ['today', 'today'],
    })
  })

  it('sends only complete conditions and drops empty groups', () => {
    const tree = {
      and: [
        { property: 's', operator: 'equals' },
        { or: [{ property: 'title', operator: 'contains', value: '' }] },
        { property: 'title', operator: 'contains', value: 'x' },
      ],
    }
    expect(toApiFilter(tree)).toEqual({
      and: [{ property: 'title', operator: 'contains', value: 'x' }],
    })
    expect(toApiFilter({ and: [{ property: 's', operator: 'equals' }] })).toBeNull()
    expect(countLeaves(tree)).toBe(3)
  })

  it('omits conditions marked for repair even when their old value still fits', () => {
    const obsolete = { property: 'o', operator: 'contains', value: 'me', needs_repair: true }
    const valid = { property: 's', operator: 'equals', value: 'done' }
    expect(leafFits(owner, obsolete)).toBe(false)
    expect(toApiFilter({ or: [{ and: [obsolete] }, valid] })).toEqual({ or: [valid] })
    expect(valuesForFilter(obsolete, [owner], 'u1')).toEqual({})
    expect(withOperator(owner, obsolete, 'is_empty')).toEqual({
      property: 'o',
      operator: 'is_empty',
    })
  })

  it('saves the person picker default when repairing a condition', () => {
    const obsolete = { property: 'o', operator: 'equals', value: 'open', needs_repair: true }
    const repaired = withOperator(owner, obsolete, 'contains')
    expect(toApiFilter(repaired, 'save')).toEqual({
      property: 'o',
      operator: 'contains',
      value: 'me',
    })
  })

  it.each([
    { prop: done, operator: 'equals', value: true },
    { prop: due, operator: 'equals', value: 'today' },
    { prop: due, operator: 'between', value: ['today', 'today'] },
    { prop: due, operator: 'overlaps', value: ['today', 'today'] },
  ])(
    'saves the $prop.type picker default for $operator after repair',
    ({ prop, operator, value }) => {
      const obsolete = { property: prop.id, operator: 'equals', value: 'open', needs_repair: true }
      expect(toApiFilter(withOperator(prop, obsolete, operator), 'save')).toEqual({
        property: prop.id,
        operator,
        value,
      })
    },
  )

  it('gives new rows the values a filter asks for', () => {
    const filter = {
      and: [
        { property: 's', operator: 'equals', value: 'done' },
        { property: 'o', operator: 'contains', value: 'me' },
        { property: 'c', operator: 'equals', value: true },
      ],
    }
    expect(valuesForFilter(filter, [status, owner, done], 'u1')).toEqual({
      s: 'done',
      o: ['u1'],
      c: true,
    })
    // An "or" offers no single value to use.
    expect(
      valuesForFilter(
        {
          or: [
            { property: 's', operator: 'equals', value: 'done' },
            { property: 'c', operator: 'equals', value: true },
          ],
        },
        [status, done],
        'u1',
      ),
    ).toEqual({})
  })

  it('builds quick filters from a cell', () => {
    expect(quickFilter(status, 'done')).toEqual({
      property: 's',
      operator: 'equals',
      value: 'done',
    })
    expect(quickFilter(status, 'done', true)).toEqual({
      property: 's',
      operator: 'does_not_equal',
      value: 'done',
    })
    expect(quickFilter(owner, [])).toEqual({ property: 'o', operator: 'is_empty' })
    expect(quickFilter(name, 'Spec')).toEqual({
      property: 'title',
      operator: 'equals',
      value: 'Spec',
    })
    expect(quickFilter(due, { start: '2026-11-17', end: null })).toEqual({
      property: 'd',
      operator: 'equals',
      value: '2026-11-17',
    })
  })
})

describe('the page a view is shown in', () => {
  const client = {
    id: 'c',
    name: 'Client',
    type: 'relation',
    config: { database_id: 'clients' },
    deleted_at: null,
  } as Property
  const filter = { and: [{ property: 'c', operator: 'contains', value: THIS_PAGE }] }

  it('fits a relation, and gives new rows the page when it is a row of the related database', () => {
    expect(leafFits(client, filter.and[0]!)).toBe(true)
    expect(valuesForFilter(filter, [client], 'u1', { id: 'acme', parentId: 'clients' })).toEqual({
      c: ['acme'],
    })
    expect(valuesForFilter(filter, [client], 'u1', { id: 'note', parentId: null })).toEqual({})
    expect(valuesForFilter(filter, [client], 'u1')).toEqual({})
  })

  it('has nothing to match outside a page, or in a page that is not a related row', () => {
    expect(lacksThisPage(filter, [client], { id: 'acme', parentId: 'clients' })).toBe(false)
    expect(lacksThisPage(filter, [client], { id: 'note', parentId: null })).toBe(true)
    expect(lacksThisPage(filter, [client], null)).toBe(true)
    expect(lacksThisPage({ and: [] }, [client], null)).toBe(false)
  })

  it('reaches a page through a rollup that lists a relation of the related rows', () => {
    const listed = { ...client, type: 'rollup', config: { function: 'show_unique' } } as Property
    expect(lacksThisPage(filter, [listed], { id: 'acme', parentId: 'clients' })).toBe(false)
    expect(lacksThisPage(filter, [listed], null)).toBe(true)
    const counted = { ...listed, config: { function: 'count' } } as Property
    expect(lacksThisPage(filter, [counted], null)).toBe(false)
  })
})
