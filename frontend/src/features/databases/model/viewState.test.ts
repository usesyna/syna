import { describe, expect, it } from 'vitest'
import { DEFAULT_CONFIG } from './types'
import type { Property } from './types'
import {
  decodeAdhoc,
  effectiveConfig,
  encodeAdhoc,
  moveVisible,
  normalizeAdhoc,
  orderGroups,
  querySpec,
  toggleVisible,
  adhocPatch,
  updateAdhoc,
  visibleProperties,
} from './viewState'

const props: Property[] = [
  { id: 'title', name: 'Name', type: 'title', config: {}, deleted_at: null },
  { id: 'a', name: 'Status', type: 'status', config: {}, deleted_at: null },
  { id: 'b', name: 'Files', type: 'files', config: {}, deleted_at: null },
  { id: 'c', name: 'Due', type: 'date', config: {}, deleted_at: null },
]

describe('unsaved view changes', () => {
  it('round-trip through the link, Unicode included', () => {
    const adhoc = {
      filter: { and: [{ property: 'title', operator: 'contains', value: 'caffè ☕' }] },
      filterRevision: 0,
      sorts: [],
    }
    expect(decodeAdhoc(encodeAdhoc(adhoc))).toEqual(adhoc)
    expect(encodeAdhoc({})).toBeNull()
    expect(decodeAdhoc('%%%')).toEqual({})
  })

  it('drop what equals the saved view', () => {
    const saved = { ...DEFAULT_CONFIG, sorts: [{ property: 'a', direction: 'ascending' as const }] }
    expect(
      normalizeAdhoc(
        saved,
        { sorts: [{ property: 'a', direction: 'ascending' }], group_by: 'a' },
        0,
      ),
    ).toEqual({
      group_by: 'a',
    })
    expect(effectiveConfig(saved, { group_by: 'a' }).group_by).toBe('a')
  })

  it('build a query the API accepts', () => {
    const spec = querySpec(
      {
        ...DEFAULT_CONFIG,
        filter: {
          and: [
            { property: 'gone', operator: 'is_empty' },
            { property: 'c', operator: 'is_empty' },
          ],
        },
        sorts: [
          { property: 'b', direction: 'ascending' },
          { property: 'c', direction: 'descending' },
        ],
        group_by: 'c',
      },
      props,
      '  plan ',
      'view-1',
    )
    expect(spec).toEqual({
      filter: { and: [{ property: 'c', operator: 'is_empty' }] },
      sorts: [{ property: 'c', direction: 'descending' }],
      group_by: null,
      search: 'plan',
      view_id: 'view-1',
    })
  })

  it('save what the link holds, ungrouping and an emptied filter included', () => {
    const saved = {
      ...DEFAULT_CONFIG,
      filter: { and: [{ property: 'a', operator: 'is_empty' }] },
      group_by: 'a',
    }
    expect(
      adhocPatch(saved, updateAdhoc(saved, null, { filter: null, group_by: null }, 0), 0),
    ).toEqual({
      filter: null,
      group_by: null,
    })
    expect(adhocPatch(saved, encodeAdhoc({ group_by: 'a' }), 0)).toBeNull()
    expect(adhocPatch(saved, null, 0)).toBeNull()
  })

  it('keeps conditions awaiting repair when saving another change to the filter', () => {
    const repair = { property: 'owner', operator: 'equals', value: 'open', needs_repair: true }
    const priority = { property: 'priority', operator: 'equals', value: 'high' }
    const saved = { ...DEFAULT_CONFIG, filter: { or: [{ and: [repair] }, priority] } }
    const urgent = { ...priority, value: 'urgent' }
    const filter = { or: [{ and: [repair] }, urgent] }
    const properties: Property[] = [
      { id: 'owner', name: 'Owner', type: 'person', config: {}, deleted_at: null },
      {
        id: 'priority',
        name: 'Priority',
        type: 'select',
        config: { options: [{ id: 'urgent', name: 'Urgent', color: 'red' }] },
        deleted_at: null,
      },
    ]

    const draft = updateAdhoc(saved, null, { filter }, 1)
    const patch = adhocPatch(saved, draft, 1)
    expect(patch).toEqual({ filter })
    expect(querySpec({ ...saved, ...patch }, properties, '', 'view-1', true)).toMatchObject({
      filter: null,
      filter_suspended: true,
      view_id: 'view-1',
    })
    const cleared = updateAdhoc(saved, draft, { filter: { or: [urgent] } }, 1)
    expect(adhocPatch(saved, cleared, 1)).toEqual({ filter: { or: [urgent] } })

    const incomplete = updateAdhoc(
      saved,
      draft,
      { filter: { or: [{ property: 'owner', operator: 'contains' }, urgent] } },
      1,
    )
    expect(adhocPatch(saved, incomplete, 1)).toBeNull()
  })

  it('keeps a repair draft through other view edits and drops it after a filter revision change', () => {
    const filter = { property: 'title', operator: 'contains', value: 'Plan' }
    const saved = { ...DEFAULT_CONFIG, filter: { ...filter, needs_repair: true } }
    const draft = updateAdhoc(saved, null, { filter, group_by: 'a' }, 1)
    const resized = { ...saved, property_widths: { title: 240 } }
    expect(normalizeAdhoc(resized, decodeAdhoc(draft), 1)).toEqual({
      filter,
      filterRevision: 1,
      group_by: 'a',
    })
    expect(adhocPatch(resized, draft, 1)).toEqual({ filter, group_by: 'a' })
    expect(adhocPatch(resized, draft, 2)).toEqual({ group_by: 'a' })
  })

  it('keeps the suspension when saving other changes from a pre-conversion draft', () => {
    const repair = { property: 'a', operator: 'is_empty', needs_repair: true }
    const saved = { ...DEFAULT_CONFIG, filter: repair }
    const draft = encodeAdhoc({ filter: null, filterRevision: 0, group_by: 'a' })
    expect(adhocPatch(saved, draft, 1)).toEqual({ group_by: 'a' })
  })

  it('scopes a trial filter to the saved view even before the client knows it is suspended', () => {
    const filter = { property: 'c', operator: 'is_empty' }
    const spec = querySpec({ ...DEFAULT_CONFIG, filter }, props, '', 'view-1')
    expect(spec.view_id).toBe('view-1')
    expect(spec.filter).toEqual(filter)
    expect(spec.filter_suspended).toBeUndefined()
  })
})

describe('properties of a view', () => {
  it('show the title first, then the order of the view', () => {
    const config = { ...DEFAULT_CONFIG, visible_properties: ['c', 'a'] }
    expect(visibleProperties(props, config).map((prop) => prop.id)).toEqual(['title', 'c', 'a'])
    expect(visibleProperties(props, DEFAULT_CONFIG).map((prop) => prop.id)).toEqual([
      'title',
      'a',
      'b',
      'c',
    ])
  })

  it('hide, show and move', () => {
    expect(toggleVisible(props, DEFAULT_CONFIG, 'b', false)).toEqual(['a', 'c'])
    expect(
      toggleVisible(props, { ...DEFAULT_CONFIG, visible_properties: ['a'] }, 'c', true),
    ).toEqual(['a', 'c'])
    expect(moveVisible(['a', 'b', 'c'], 'c', 'a')).toEqual(['c', 'a', 'b'])
    expect(moveVisible(['a', 'b', 'c'], 'a', null)).toEqual(['b', 'c', 'a'])
  })
})

describe('groups', () => {
  it('follow the order of the view and mark the hidden ones', () => {
    const groups = [
      { key: null, count: 1, hidden: false },
      { key: 'x', count: 0, hidden: false },
      { key: 'y', count: 4, hidden: false },
    ]
    const ordered = orderGroups(groups, {
      ...DEFAULT_CONFIG,
      group_order: ['y', null],
      hidden_groups: ['x'],
      hide_empty_groups: false,
    })
    expect(ordered.map((group) => [group.key, group.hidden])).toEqual([
      ['y', false],
      [null, false],
      ['x', true],
    ])
    expect(
      orderGroups(groups, { ...DEFAULT_CONFIG, hide_empty_groups: true }).map((group) => group.key),
    ).toEqual([null, 'y'])
  })
})
