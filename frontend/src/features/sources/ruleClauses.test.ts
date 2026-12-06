import { describe, expect, it } from 'vitest'
import {
  clausesOf,
  conditionsFrom,
  conditionsOf,
  draftsOf,
  moved,
  placeOf,
  routeOf,
  ruleLevel,
  ruleTargets,
  seedOf,
  seedOfSuggestion,
  splitValues,
  tally,
} from './ruleClauses'
import type { UnroutedItem } from './api'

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

describe('editing the clauses of a saved rule', () => {
  it('gives back every clause it tests, and none for a rule that takes everything', () => {
    const conditions = {
      labels: ['ops'],
      fields: { repository: ['syna-*', 'infra'] },
      text_contains: 'cache',
    }
    const drafts = draftsOf(conditions)
    expect(drafts).toEqual([
      { kind: 'labels', field: '', text: 'ops' },
      { kind: 'field', field: 'repository', text: 'syna-*, infra' },
      { kind: 'text', field: '', text: 'cache' },
    ])
    expect(conditionsFrom(drafts)).toEqual(conditions)
    expect(draftsOf({})).toEqual([])
    expect(conditionsFrom([])).toEqual({})
  })

  it('keeps several fields, each once, and waits for every clause to say something', () => {
    expect(
      conditionsFrom([
        { kind: 'field', field: 'repository', text: 'syna' },
        { kind: 'field', field: 'channel', text: 'ops' },
      ]),
    ).toEqual({ fields: { repository: ['syna'], channel: ['ops'] } })
    expect(
      conditionsFrom([
        { kind: 'field', field: 'repository', text: 'syna' },
        { kind: 'field', field: 'repository', text: 'infra' },
      ]),
    ).toBeNull()
    expect(
      conditionsFrom([
        { kind: 'labels', field: '', text: 'ops' },
        { kind: 'labels', field: '', text: 'infra' },
      ]),
    ).toBeNull()
    expect(
      conditionsFrom([
        { kind: 'labels', field: '', text: 'ops' },
        { kind: 'authors', field: '', text: ' ' },
      ]),
    ).toBeNull()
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

describe('where a rule may file', () => {
  it('includes a workspace where the person administers only a project', () => {
    const workspaces = [
      { id: 'own', kind: 'company', role: 'admin' as const },
      { id: 'project', kind: 'company', role: 'editor' as const },
      { id: 'none', kind: 'company', role: 'editor' as const },
      { id: 'me', kind: 'personal', role: 'owner' as const },
    ]
    const projects: Record<string, { role: 'admin' | 'editor' }[]> = {
      project: [{ role: 'editor' }, { role: 'admin' }],
      none: [{ role: 'editor' }],
    }
    expect(ruleTargets(workspaces, (id) => projects[id]).map((item) => item.id)).toEqual([
      'own',
      'project',
    ])
  })
})

describe('the routing log', () => {
  it('names the rule by its place now, or says how the item got there', () => {
    const ids = ['a', 'b']
    expect(routeOf({ via: 'rule', rule_id: 'b' }, ids)).toEqual({ kind: 'rule', position: 1 })
    expect(routeOf({ via: 'rule', rule_id: null }, ids)).toEqual({ kind: 'removed' })
    expect(routeOf({ via: 'default', rule_id: null }, ids)).toEqual({ kind: 'default' })
    expect(routeOf({ via: 'parent', rule_id: 'a' }, ids)).toEqual({ kind: 'parent' })
  })

  it('never calls removed a rule the list does not show, nor before the list is there', () => {
    expect(routeOf({ via: 'rule', rule_id: 'c' }, ['a', 'b'])).toEqual({ kind: 'anyRule' })
    expect(routeOf({ via: 'rule', rule_id: 'a' }, [])).toEqual({ kind: 'anyRule' })
  })

  it('says where an item was filed, and where it is now when it moved or that is unknown', () => {
    const now = { project_id: 'p2' }
    expect(placeOf({ ...now, filed_workspace_id: 'w', filed_project_id: 'p2' })).toEqual({
      filed: { workspaceId: 'w', projectId: 'p2' },
      now: false,
    })
    expect(placeOf({ ...now, filed_workspace_id: 'w', filed_project_id: 'p1' })).toEqual({
      filed: { workspaceId: 'w', projectId: 'p1' },
      now: true,
    })
    expect(placeOf({ ...now, filed_workspace_id: null, filed_project_id: null })).toEqual({
      filed: null,
      now: true,
    })
  })

  it('counts the rules in their order before the other routes', () => {
    expect(
      tally([
        { kind: 'default' },
        { kind: 'rule', position: 1 },
        { kind: 'removed' },
        { kind: 'rule', position: 0 },
        { kind: 'anyRule' },
        { kind: 'rule', position: 1 },
      ]),
    ).toEqual([
      { route: { kind: 'rule', position: 0 }, count: 1 },
      { route: { kind: 'rule', position: 1 }, count: 2 },
      { route: { kind: 'anyRule' }, count: 1 },
      { route: { kind: 'default' }, count: 1 },
      { route: { kind: 'removed' }, count: 1 },
    ])
    expect(tally([])).toEqual([])
  })
})

describe('a rule made from what waits', () => {
  const waiting = {
    id: 'w1',
    workspace_id: 'acme',
    type: 'pull_request',
    fields: { repository: 'acme/infra', channel: 'ops' },
    suggestion: null,
    min_level_rank: 0,
  } as unknown as UnroutedItem

  it('takes items sharing its first grouping field, in the workspace where it waits', () => {
    expect(seedOf(waiting)).toEqual({
      key: 'item:w1',
      conditions: { fields: { repository: ['acme/infra'] } },
      workspaceId: 'acme',
      projectId: undefined,
      levelRank: 0,
    })
  })

  it('starts at the lowest level the item may be filed at', () => {
    expect(seedOf({ ...waiting, min_level_rank: 20 }).levelRank).toBe(20)
    const suggestion = {
      workspace_id: 'acme',
      project_id: 'infra',
      level_rank: 10,
      field: 'repository',
      value: 'acme/infra',
      count: 2,
    }
    expect(seedOf({ ...waiting, min_level_rank: 20, suggestion }).levelRank).toBe(20)
  })

  it('takes items of its type when no field can be tested for its value alone', () => {
    expect(seedOf({ ...waiting, fields: {} }).conditions).toEqual({
      item_types: ['pull_request'],
    })
    expect(
      seedOf({ ...waiting, fields: { folder: 'Legal, Finance', space: 'a*' } }).conditions,
    ).toEqual({
      item_types: ['pull_request'],
    })
  })

  it('rests on another field when the one of its suggestion cannot be tested alone', () => {
    const suggestion = {
      workspace_id: 'acme',
      project_id: 'infra',
      level_rank: 20,
      field: 'folder',
      value: 'Legal, Finance',
      count: 2,
    }
    expect(seedOf({ ...waiting, suggestion }).conditions).toEqual({
      fields: { repository: ['acme/infra'] },
    })
  })

  it('rests on the field of its suggestion and files where it is suggested', () => {
    const suggestion = {
      workspace_id: 'acme',
      project_id: 'infra',
      level_rank: 20,
      field: 'channel',
      value: 'ops',
      count: 5,
    }
    expect(seedOf({ ...waiting, suggestion })).toMatchObject({
      conditions: { fields: { channel: ['ops'] } },
      projectId: 'infra',
      levelRank: 20,
    })
    expect(
      seedOfSuggestion({
        conditions: {
          labels: [],
          item_types: [],
          authors: [],
          fields: { channel: ['ops'] },
          text_contains: null,
        },
        suggestion,
        waiting: 3,
      }),
    ).toMatchObject({
      key: 'suggestion:channel:ops',
      conditions: { fields: { channel: ['ops'] } },
      workspaceId: 'acme',
      projectId: 'infra',
      levelRank: 20,
    })
  })
})

describe('the level of a new rule', () => {
  const levels = [{ rank: 0 }, { rank: 10 }, { rank: 20 }, { rank: 30 }]

  it('starts at or above both the project level and the one asked for', () => {
    expect(ruleLevel(levels, 10, null, false)).toBe(10)
    expect(ruleLevel(levels, 10, 20, false)).toBe(20)
    expect(ruleLevel(levels, 20, 10, false)).toBe(20)
    // An item's lowest level need not be one of the workspace: the next one up.
    expect(ruleLevel(levels, 10, 15, false)).toBe(20)
    expect(ruleLevel(levels, undefined, 20, false)).toBeUndefined()
  })

  it('keeps the level picked by hand as it is', () => {
    expect(ruleLevel(levels, 20, 0, true)).toBe(0)
    expect(ruleLevel(levels, 20, null, true)).toBe(20)
  })
})
