import { describe, expect, it } from 'vitest'
import { columnWrapLimit, DEFAULT_CONFIG } from './types'
import type { Property } from './types'
import {
  decodeAdhoc,
  effectiveConfig,
  encodeAdhoc,
  normalizeAdhoc,
  needsFilterReview,
  orderGroups,
  querySpec,
  adhocPatch,
  shownView,
  unsavedView,
  updateAdhoc,
  visibleProperties,
} from './viewState'

const props: Property[] = [
  { id: 'title', name: 'Name', type: 'title', config: {}, deleted_at: null },
  { id: 'a', name: 'Status', type: 'status', config: {}, deleted_at: null },
  { id: 'b', name: 'Files', type: 'files', config: {}, deleted_at: null },
  { id: 'c', name: 'Due', type: 'date', config: {}, deleted_at: null },
]

const draftContext = { schemaVersion: 3, filterRevision: 0, properties: props }

describe('unsaved view changes', () => {
  it('go with a question as the table runs them, cleared ones too', () => {
    const saved = { ...DEFAULT_CONFIG, group_by: 'a' }
    const asked = (adhoc: Parameters<typeof unsavedView>[0]) =>
      unsavedView(adhoc, querySpec(effectiveConfig(saved, adhoc), props, '', 'view-1', 0))
    expect(asked({})).toBeUndefined()
    expect(asked({ group_by: null })).toEqual({ group_by: null })
    const leaf = { property: 'c', operator: 'is_empty' }
    expect(asked({ filter: { and: [leaf, { property: 'gone', operator: 'is_empty' }] } })).toEqual({
      filter: { and: [leaf] },
    })
  })

  it('come back with the answer they were asked about, under what it changed', () => {
    const leaf = { property: 'c', operator: 'is_empty' }
    const shown = {
      database_id: 'd',
      view_id: null,
      changes: ['sorts' as const],
      filter: null,
      sorts: [{ property: 'c', direction: 'ascending' }],
      group_by: null,
      unsaved: { filter: leaf, sorts: [], group_by: null },
    }
    expect(shownView(shown)).toEqual({
      filter: { and: [leaf] },
      sorts: shown.sorts,
      group_by: null,
    })
    expect(shownView({ ...shown, unsaved: {} })).toEqual({ sorts: shown.sorts })
  })

  it('round-trip through the link, Unicode included', () => {
    const adhoc = {
      filter: { and: [{ property: 'title', operator: 'contains', value: 'caffè ☕' }] },
      filterRevision: 0,
      schemaVersion: 3,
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
        draftContext,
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
      0,
    )
    expect(spec).toEqual({
      filter: { and: [{ property: 'c', operator: 'is_empty' }] },
      sorts: [{ property: 'c', direction: 'descending' }],
      group_by: 'c',
      group_dates_by: 'month',
      search: 'plan',
      view_id: 'view-1',
      filter_revision: 0,
    })
  })

  it('save what the link holds, ungrouping and an emptied filter included', () => {
    const saved = {
      ...DEFAULT_CONFIG,
      filter: { and: [{ property: 'a', operator: 'is_empty' }] },
      group_by: 'a',
    }
    expect(
      adhocPatch(
        saved,
        updateAdhoc(saved, null, { filter: null, group_by: null }, draftContext),
        draftContext,
      ),
    ).toEqual({
      filter: null,
      group_by: null,
    })
    expect(adhocPatch(saved, encodeAdhoc({ group_by: 'a' }), draftContext)).toBeNull()
    expect(adhocPatch(saved, null, draftContext)).toBeNull()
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

    const context = { ...draftContext, filterRevision: 1, properties }
    const draft = updateAdhoc(saved, null, { filter }, context)
    const patch = adhocPatch(saved, draft, context)
    expect(patch).toEqual({ filter })
    expect(querySpec({ ...saved, ...patch }, properties, '', 'view-1', 1, true)).toMatchObject({
      filter_suspended: true,
      view_id: 'view-1',
    })
    expect(querySpec({ ...saved, ...patch }, properties, '', 'view-1', 1, true)).not.toHaveProperty(
      'filter',
    )
    const cleared = updateAdhoc(saved, draft, { filter: { or: [urgent] } }, context)
    expect(adhocPatch(saved, cleared, context)).toEqual({ filter: { or: [urgent] } })

    const incomplete = updateAdhoc(
      saved,
      draft,
      { filter: { or: [{ property: 'owner', operator: 'contains' }, urgent] } },
      context,
    )
    expect(adhocPatch(saved, incomplete, context)).toBeNull()
  })

  it('keeps a repair draft through other view edits and drops it after a filter revision change', () => {
    const filter = { property: 'title', operator: 'contains', value: 'Plan' }
    const saved = { ...DEFAULT_CONFIG, filter: { ...filter, needs_repair: true } }
    const context = { ...draftContext, filterRevision: 1 }
    const draft = updateAdhoc(saved, null, { filter, group_by: 'a' }, context)
    const resized = { ...saved, property_widths: { title: 240 } }
    expect(normalizeAdhoc(resized, decodeAdhoc(draft), context)).toEqual({
      filter,
      filterRevision: 1,
      schemaVersion: 3,
      group_by: 'a',
    })
    expect(adhocPatch(resized, draft, context)).toEqual({ filter, group_by: 'a' })
    expect(adhocPatch(resized, draft, { ...context, filterRevision: 2 })).toEqual({ group_by: 'a' })
  })

  it('keeps the suspension when saving other changes from a pre-conversion draft', () => {
    const repair = { property: 'a', operator: 'is_empty', needs_repair: true }
    const saved = { ...DEFAULT_CONFIG, filter: repair }
    const draft = encodeAdhoc({ filter: null, filterRevision: 0, schemaVersion: 3, group_by: 'a' })
    expect(adhocPatch(saved, draft, { ...draftContext, filterRevision: 1 })).toEqual({
      group_by: 'a',
    })
  })

  it('drops a bound filter when only the schema changes', () => {
    const filter = { property: 'title', operator: 'equals', value: 'Work' }
    const draft = updateAdhoc(DEFAULT_CONFIG, null, { filter, group_by: 'a' }, draftContext)
    const after = { ...draftContext, schemaVersion: draftContext.schemaVersion + 1 }
    expect(normalizeAdhoc(DEFAULT_CONFIG, decodeAdhoc(draft), after)).toEqual({ group_by: 'a' })
    expect(adhocPatch(DEFAULT_CONFIG, draft, after)).toEqual({ group_by: 'a' })
  })

  it('keeps a valid legacy filter for local queries and binds it only after review', () => {
    const filter = { property: 'title', operator: 'contains', value: 'Plan' }
    const encoded = encodeAdhoc({ filter })
    const adhoc = normalizeAdhoc(DEFAULT_CONFIG, decodeAdhoc(encoded), draftContext)
    expect(needsFilterReview(adhoc)).toBe(true)
    expect(
      querySpec(effectiveConfig(DEFAULT_CONFIG, adhoc), props, '', 'view-1', 0).filter,
    ).toEqual(filter)
    expect(adhocPatch(DEFAULT_CONFIG, encoded, draftContext)).toBeNull()
    const editedSorts = updateAdhoc(DEFAULT_CONFIG, encoded, { group_by: 'a' }, draftContext)
    expect(needsFilterReview(decodeAdhoc(editedSorts))).toBe(true)
    const reviewed = updateAdhoc(DEFAULT_CONFIG, encoded, { filter }, draftContext)
    expect(decodeAdhoc(reviewed)).toEqual({ filter, schemaVersion: 3, filterRevision: 0 })
    expect(adhocPatch(DEFAULT_CONFIG, reviewed, draftContext)).toEqual({ filter })
  })

  it('ignores a malformed legacy filter or one with a condition that no longer fits', () => {
    for (const filter of [
      { and: null },
      {
        or: [
          { property: 'title', operator: 'is_empty' },
          { property: 'gone', operator: 'is_empty' },
        ],
      },
      { property: 'c', operator: 'equals', value: false },
    ]) {
      const encoded = btoa(JSON.stringify({ filter, group_by: 'a' }))
      expect(normalizeAdhoc(DEFAULT_CONFIG, decodeAdhoc(encoded), draftContext)).toEqual({
        group_by: 'a',
      })
    }
  })

  it('scopes a trial filter to the saved view even before the client knows it is suspended', () => {
    const filter = { property: 'c', operator: 'is_empty' }
    const spec = querySpec({ ...DEFAULT_CONFIG, filter }, props, '', 'view-1', 0)
    expect(spec.view_id).toBe('view-1')
    expect(spec.filter).toEqual(filter)
    expect(spec.filter_suspended).toBeUndefined()
  })

  it('keeps a condition shown with a hidden page for the server to evaluate as saved', () => {
    const linked: Property[] = [
      ...props,
      { id: 'd', name: 'Docs', type: 'page', config: {}, deleted_at: null },
      { id: 'e', name: 'Tasks', type: 'relation', config: {}, deleted_at: null },
    ]
    const filter = {
      or: [
        { property: 'd', operator: 'contains', value: '(hidden page)' },
        { property: 'e', operator: 'contains', value: '(hidden row)' },
        { property: 'd', operator: 'contains', value: 'not a page' },
        { property: 'e', operator: 'contains', value: '(hidden page)' },
      ],
    }
    const spec = querySpec({ ...DEFAULT_CONFIG, filter }, linked, '', 'view-1', 0)
    expect(spec.filter).toEqual({ or: filter.or.slice(0, 2) })
  })
})

describe('properties of a view', () => {
  it('lets a column override either setting of the view-wide wrap option', () => {
    const [title] = props
    expect(columnWrapLimit(DEFAULT_CONFIG, title!)).toBe(1)
    const wrapAll = { ...DEFAULT_CONFIG, wrap_cells: true }
    expect(columnWrapLimit(wrapAll, title!)).toBe('all')
    expect(columnWrapLimit({ ...wrapAll, property_wrap_limits: { title: 1 } }, title!)).toBe(1)
    expect(columnWrapLimit({ ...DEFAULT_CONFIG, property_wrap_limits: { title: 2 } }, title!)).toBe(
      2,
    )
  })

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
})

describe('groups', () => {
  it('follow the order of the view and mark the hidden ones', () => {
    const groups = [
      { key: null, count: 1, hidden: false, relation: null },
      { key: 'x', count: 0, hidden: false, relation: null },
      { key: 'y', count: 4, hidden: false, relation: null },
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
