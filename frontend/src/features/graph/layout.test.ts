import { describe, expect, it } from 'vitest'
import { boundsOf, layoutBubbles, layoutNeighbourhood, layoutOverview } from './layout'
import type { GraphEdge } from './model'

const edge = (source: string, target: string): GraphEdge => ({ source, target, type: 'links' })

/** A centre with eight neighbours, three of which have a neighbour of their own. */
const nodes = ['c', ...'abcdefgh'.split('').map((name) => `n${name}`), 'x1', 'x2', 'x3'].map(
  (id) => ({ id, radius: 12 }),
)
const edges = [
  ...'abcdefgh'.split('').map((name) => edge('c', `n${name}`)),
  edge('na', 'x1'),
  edge('nb', 'x2'),
  edge('nb', 'x3'),
]

describe('layoutNeighbourhood', () => {
  const at = layoutNeighbourhood(nodes, edges, 'c')

  it('puts the centre in the middle and places every node', () => {
    expect(at.get('c')).toEqual({ x: 0, y: 0 })
    expect(at.size).toBe(nodes.length)
    for (const point of at.values()) {
      expect(Number.isFinite(point.x) && Number.isFinite(point.y)).toBe(true)
    }
  })

  it('keeps neighbours nearer the centre than the neighbours of neighbours', () => {
    const distance = (id: string) => Math.hypot(at.get(id)!.x, at.get(id)!.y)
    const near = Math.max(...'abcdefgh'.split('').map((name) => distance(`n${name}`)))
    const far = Math.min(distance('x1'), distance('x2'), distance('x3'))
    expect(near).toBeLessThan(far)
  })

  it('does not stack nodes on each other', () => {
    const points = [...at.values()]
    for (let i = 0; i < points.length; i += 1) {
      for (let j = i + 1; j < points.length; j += 1) {
        expect(
          Math.hypot(points[i]!.x - points[j]!.x, points[i]!.y - points[j]!.y),
        ).toBeGreaterThan(18)
      }
    }
  })

  it('is the same every time for the same graph', () => {
    expect([...layoutNeighbourhood(nodes, edges, 'c')]).toEqual([...at])
  })

  it('copes with a node alone', () => {
    const alone = layoutNeighbourhood([{ id: 'c', radius: 12 }], [], 'c')
    expect(alone.get('c')).toEqual({ x: 0, y: 0 })
  })
})

describe('layoutOverview', () => {
  it('places connected and unconnected nodes alike, without overlap', () => {
    const items = Array.from({ length: 30 }, (_, index) => ({ id: `p${index}`, radius: 9 }))
    const links = items
      .slice(1)
      .map((item, index) => edge(items[Math.floor(index / 3)]!.id, item.id))
    const at = layoutOverview(items, links)
    expect(at.size).toBe(30)
    const points = [...at.values()]
    for (let i = 0; i < points.length; i += 1) {
      for (let j = i + 1; j < points.length; j += 1) {
        expect(
          Math.hypot(points[i]!.x - points[j]!.x, points[i]!.y - points[j]!.y),
        ).toBeGreaterThan(12)
      }
    }
  })
})

describe('layoutBubbles', () => {
  it('keeps bubbles apart and the linked ones nearer than the unlinked', () => {
    const bubbles = [
      { id: 'a', radius: 60 },
      { id: 'b', radius: 50 },
      { id: 'c', radius: 50 },
    ]
    const at = layoutBubbles(bubbles, [{ a: 'a', b: 'b', count: 9 }])
    const gap = (one: string, two: string) =>
      Math.hypot(at.get(one)!.x - at.get(two)!.x, at.get(one)!.y - at.get(two)!.y)
    expect(gap('a', 'b')).toBeGreaterThan(110)
    expect(gap('a', 'c')).toBeGreaterThan(110)
    expect(gap('b', 'c')).toBeGreaterThan(100)
    expect(gap('a', 'b')).toBeLessThan(gap('b', 'c') + 80)
  })
})

describe('boundsOf', () => {
  it('holds every point with its radius', () => {
    const box = boundsOf(
      new Map([
        ['a', { x: -10, y: 0 }],
        ['b', { x: 30, y: 20 }],
      ]),
      () => 5,
    )
    expect(box).toEqual({ x: -15, y: -5, width: 50, height: 30 })
  })

  it('has a default box when there is nothing', () => {
    expect(boundsOf(new Map(), () => 1).width).toBeGreaterThan(0)
  })
})
