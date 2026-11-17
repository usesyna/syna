import { describe, expect, it } from 'vitest'
import {
  bridgesOf,
  bubblesOf,
  depthsFrom,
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
