import { describe, expect, it } from 'vitest'
import {
  bridgesOf,
  bubblesOf,
  categoryCounts,
  categoryOf,
  depthsFrom,
  filterGraph,
  findNodes,
  groupLeaves,
  mergePages,
  neighboursOf,
  relationsOf,
  shapeOf,
  stepTowards,
} from './model'
import type { GraphEdge, GraphNode } from './model'

const node = (id: string, patch: Partial<GraphNode> = {}): GraphNode => ({
  id,
  type: 'page',
  ref_id: id.split(':')[1] ?? id,
  label: id,
  kind: 'doc',
  item_type: null,
  project_id: null,
  level_rank: 10,
  degree: null,
  icon: null,
  ...patch,
})
const edge = (source: string, target: string, type: GraphEdge['type'] = 'links'): GraphEdge => ({
  source,
  target,
  type,
})

describe('mergePages', () => {
  it('keeps one of each node and edge, and drops an edge to a node it was not given', () => {
    const merged = mergePages([
      { nodes: [node('page:a'), node('page:b')], edges: [edge('page:a', 'page:b')] },
      {
        nodes: [node('page:b'), node('page:c')],
        edges: [edge('page:a', 'page:b'), edge('page:b', 'page:c'), edge('page:b', 'page:hidden')],
      },
    ])
    expect(merged.nodes.map((item) => item.id)).toEqual(['page:a', 'page:b', 'page:c'])
    expect(merged.edges).toHaveLength(2)
  })
})

describe('depthsFrom and neighboursOf', () => {
  const edges = [edge('a', 'b'), edge('c', 'b'), edge('c', 'd')]
  it('counts hops either way along an edge', () => {
    expect(Object.fromEntries(depthsFrom('a', edges))).toEqual({ a: 0, b: 1, c: 2, d: 3 })
  })
  it('lists who is joined to a node', () => {
    expect([...neighboursOf('b', edges)].sort()).toEqual(['a', 'c'])
  })
})

describe('relationsOf', () => {
  it('groups by edge type and direction, in a fixed order', () => {
    const nodes = ['c', 'a', 'b', 'p'].map((id) => node(id))
    const edges = [
      edge('c', 'a'),
      edge('b', 'c'),
      edge('c', 'p', 'parent'),
      edge('c', 'a', 'cites'),
    ]
    const groups = relationsOf('c', nodes, edges)
    expect(groups.map((group) => group.key)).toEqual([
      'links:out',
      'links:in',
      'cites:out',
      'parent:out',
    ])
    expect(groups[0]!.nodes.map((item) => item.id)).toEqual(['a'])
  })
})

describe('shapeOf', () => {
  it('tells a fact from a source, and leaves other types as they are', () => {
    expect(shapeOf({ type: 'item', kind: 'fact' })).toBe('fact')
    expect(shapeOf({ type: 'item', kind: 'source' })).toBe('source')
    expect(shapeOf({ type: 'whiteboard', kind: 'whiteboard' })).toBe('whiteboard')
  })
})

describe('stepTowards', () => {
  const candidates = [
    { id: 'left', x: -100, y: 5 },
    { id: 'right', x: 100, y: -5 },
    { id: 'right-far', x: 300, y: 0 },
    { id: 'down', x: 0, y: 80 },
  ]
  it('moves to the neighbour in the direction of the arrow', () => {
    const from = { x: 0, y: 0 }
    expect(stepTowards(from, candidates, 'ArrowLeft')).toBe('left')
    expect(stepTowards(from, candidates, 'ArrowRight')).toBe('right')
    expect(stepTowards(from, candidates, 'ArrowDown')).toBe('down')
  })
  it('stays put when nothing lies that way', () => {
    expect(stepTowards({ x: 0, y: 0 }, candidates, 'ArrowUp')).toBeNull()
  })
})

describe('bubblesOf and bridgesOf', () => {
  it('sums a project over its kinds, biggest first', () => {
    const bubbles = bubblesOf([
      { project_id: 'p1', project_name: 'One', node_type: 'page', kind: 'doc', count: 3 },
      { project_id: 'p2', project_name: 'Two', node_type: 'page', kind: 'doc', count: 9 },
      { project_id: 'p1', project_name: 'One', node_type: 'item', kind: 'fact', count: 4 },
    ])
    expect(bubbles.map((bubble) => [bubble.id, bubble.total])).toEqual([
      ['p2', 9],
      ['p1', 7],
    ])
    expect(bubbles[1]!.parts[0]).toEqual({ type: 'item', kind: 'fact', count: 4 })
  })

  it('counts the links between two projects once, whichever way they point', () => {
    const nodes = [
      node('a', { project_id: 'p1' }),
      node('b', { project_id: 'p2' }),
      node('c', { project_id: 'p1' }),
    ]
    const bridges = bridgesOf(nodes, [edge('a', 'b'), edge('b', 'c'), edge('a', 'c')])
    expect(bridges).toEqual([{ a: 'p1', b: 'p2', count: 2 }])
  })
})

describe('groupLeaves', () => {
  /** A connection with twelve imported items, two of them also cited by a page. */
  const hub = node('connection:gh', { type: 'connection', kind: 'github', label: 'GitHub' })
  const items = Array.from({ length: 12 }, (_, index) =>
    node(`item:${index}`, { type: 'item', kind: 'source' }),
  )
  const page = node('page:p')
  const nodes = [hub, page, ...items]
  const edges = [
    ...items.map((item) => edge(item.id, hub.id, 'imported_by')),
    edge(page.id, 'item:0', 'cites'),
    edge(page.id, 'item:1', 'cites'),
  ]

  it('folds the leaves of a hub into one node that counts only them', () => {
    const folded = groupLeaves(nodes, edges)
    expect(folded.groups).toHaveLength(1)
    const group = folded.groups[0]!
    expect(group.id).toBe('group:connection:gh')
    expect(group.members.map((member) => member.id).sort()).toEqual(
      items
        .slice(2)
        .map((item) => item.id)
        .sort(),
    )
    expect(group.shape).toBe('source')
    // The members go; the items linked to something else stay, and so does the hub.
    expect(folded.nodes.map((item) => item.id).sort()).toEqual(
      [hub.id, page.id, 'item:0', 'item:1'].sort(),
    )
    expect(folded.edges).toContainEqual({
      source: 'group:connection:gh',
      target: hub.id,
      type: 'imported_by',
    })
    expect(folded.edges.some((item) => item.source === 'item:5')).toBe(false)
    expect(folded.groupOf.get('item:5')).toBe('group:connection:gh')
  })

  it('leaves a hub with few leaves, an open hub and a pair alone', () => {
    expect(groupLeaves(nodes, edges, { threshold: 10 }).groups).toHaveLength(0)
    const opened = groupLeaves(nodes, edges, { open: new Set([hub.id]) })
    expect(opened.groups).toHaveLength(0)
    expect(opened.nodes).toHaveLength(nodes.length)
    const pair = groupLeaves([node('a'), node('b')], [edge('a', 'b')], { threshold: 0 })
    expect(pair.groups).toHaveLength(0)
  })

  it('counts what it was given and nothing else', () => {
    // A reader who can read five of the items gets a hub with five leaves: no group, no count.
    const visible = groupLeaves(
      [hub, ...items.slice(0, 5)],
      edges.filter((item) => item.type === 'imported_by').slice(0, 5),
    )
    expect(visible.groups).toHaveLength(0)
    expect(visible.nodes).toHaveLength(6)
    const ten = groupLeaves(
      [hub, ...items.slice(0, 10)],
      edges.filter((item) => item.type === 'imported_by').slice(0, 10),
    )
    expect(ten.groups[0]!.members).toHaveLength(10)
  })
})

describe('filterGraph and categories', () => {
  const nodes = [
    node('page:a'),
    node('page:db', { kind: 'database' }),
    node('page:row', { kind: 'row' }),
    node('item:f', { type: 'item', kind: 'fact' }),
    node('item:s', { type: 'item', kind: 'source' }),
    node('connection:c', { type: 'connection', kind: 'github' }),
    node('person:p', { type: 'person', kind: null }),
    node('whiteboard:w', { type: 'whiteboard', kind: 'whiteboard' }),
  ]
  const edges = [
    edge('page:a', 'item:s', 'cites'),
    edge('page:row', 'page:db', 'parent'),
    edge('item:f', 'item:s', 'evidence'),
    edge('item:s', 'connection:c', 'imported_by'),
    edge('page:a', 'person:p', 'authored_by'),
    edge('whiteboard:w', 'page:a', 'links'),
  ]

  it('sorts every node into a category, databases apart from pages', () => {
    expect(nodes.map(categoryOf)).toEqual([
      'page',
      'database',
      'database',
      'fact',
      'source',
      'connection',
      'person',
      'whiteboard',
    ])
    expect(categoryCounts(nodes).find((entry) => entry.category === 'database')?.count).toBe(2)
  })

  it('hides a category with its edges, and what is left without any', () => {
    const shown = filterGraph(nodes, edges, new Set(['source']), new Set())
    expect(shown.nodes.map((item) => item.id).sort()).toEqual(
      ['page:a', 'page:db', 'page:row', 'person:p', 'whiteboard:w'].sort(),
    )
    expect(shown.edges.some((item) => item.target === 'item:s')).toBe(false)
  })

  it('hides an edge type, and keeps the centre whatever happens', () => {
    const shown = filterGraph(
      nodes,
      edges,
      new Set(['page']),
      new Set(['authored_by']),
      new Set(['page:a']),
    )
    expect(shown.nodes.map((item) => item.id)).toContain('page:a')
    expect(shown.nodes.map((item) => item.id)).not.toContain('person:p')
  })
})

describe('findNodes', () => {
  it('finds by a part of the name, accents and case aside, beginnings first', () => {
    const nodes = [
      node('a', { label: 'Roadmap for Q3', degree: 1 }),
      node('b', { label: 'Q3 roadmap', degree: 0 }),
      node('c', { label: 'Città e roadmap', degree: 9 }),
      node('d', { label: 'Budget', degree: 4 }),
    ]
    expect(findNodes(nodes, 'ROADMAP').map((item) => item.id)).toEqual(['a', 'c', 'b'])
    expect(findNodes(nodes, 'citta').map((item) => item.id)).toEqual(['c'])
    expect(findNodes(nodes, '  ')).toEqual([])
  })
})
