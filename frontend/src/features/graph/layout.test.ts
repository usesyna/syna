import { describe, expect, it } from 'vitest'
import {
  boundsOf,
  componentsOf,
  layoutBubbles,
  layoutNeighbourhood,
  layoutOverview,
  packBoxes,
  placeMembers,
} from './layout'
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

  /** Two linked communities, a star, and islands of one, two and three nodes. */
  function scattered() {
    const ids: string[] = []
    const links: GraphEdge[] = []
    for (let i = 0; i < 40; i += 1) {
      ids.push(`a${i}`)
      if (i > 0) links.push(edge(`a${Math.floor(i / 2)}`, `a${i}`))
    }
    for (let i = 0; i < 12; i += 1) {
      ids.push(`s${i}`)
      if (i > 0) links.push(edge('s0', `s${i}`))
    }
    for (let i = 0; i < 9; i += 1) {
      const size = (i % 3) + 1
      for (let j = 0; j < size; j += 1) {
        ids.push(`i${i}.${j}`)
        if (j > 0) links.push(edge(`i${i}.${j - 1}`, `i${i}.${j}`))
      }
    }
    return { nodes: ids.map((id) => ({ id, radius: 10 })), edges: links }
  }

  it('packs the disconnected parts side by side without overlap', () => {
    const { nodes: items, edges: links } = scattered()
    const at = layoutOverview(items, links)
    expect(at.size).toBe(items.length)
    const parts = componentsOf(
      items.map((item) => item.id),
      links,
    )
    expect(parts.map((part) => part.length).slice(0, 2)).toEqual([40, 12])
    const boxes = parts.map((part) =>
      boundsOf(new Map(part.map((id) => [id, at.get(id)!])), () => 10),
    )
    for (let i = 0; i < boxes.length; i += 1) {
      for (let j = i + 1; j < boxes.length; j += 1) {
        const [a, b] = [boxes[i]!, boxes[j]!]
        const apart =
          a.x + a.width <= b.x ||
          b.x + b.width <= a.x ||
          a.y + a.height <= b.y ||
          b.y + b.height <= a.y
        expect(apart).toBe(true)
      }
    }
    // Centred on the origin, wider than tall like a screen.
    const whole = boundsOf(at, () => 10)
    expect(Math.abs(whole.x + whole.width / 2)).toBeLessThan(1)
    expect(whole.width).toBeGreaterThan(whole.height * 0.8)
  })

  it('is the same every time for the same graph', () => {
    const { nodes: items, edges: links } = scattered()
    expect([...layoutOverview(items, links)]).toEqual([
      ...layoutOverview([...items].reverse(), links),
    ])
  })

  it('lays out a graph of a few thousand nodes', () => {
    const items = Array.from({ length: 2500 }, (_, index) => ({ id: `n${index}`, radius: 11 }))
    const links = items.slice(1).flatMap((item, index) => {
      const own = edge(items[Math.floor(index / 3)]!.id, item.id)
      return index % 4 ? [own] : [own, edge(item.id, items[(index * 7) % items.length]!.id)]
    })
    const at = layoutOverview(items, links)
    expect(at.size).toBe(2500)
    for (const point of at.values()) expect(Number.isFinite(point.x + point.y)).toBe(true)
  })
})

describe('packBoxes', () => {
  it('puts the tallest first and wraps rows at about the aspect ratio', () => {
    const corners = packBoxes(
      [
        { width: 100, height: 100 },
        { width: 300, height: 300 },
        { width: 100, height: 100 },
        { width: 100, height: 100 },
      ],
      1,
      10,
    )
    expect(corners[1]!.y).toBe(0)
    for (const corner of corners) expect(corner.x).toBeGreaterThanOrEqual(0)
  })
})

describe('placeMembers', () => {
  it('opens a group beyond it, away from its hub, without covering what is drawn', () => {
    const at = new Map([
      ['hub', { x: 0, y: 0 }],
      ['other', { x: -80, y: 0 }],
    ])
    const members = Array.from({ length: 20 }, (_, index) => ({ id: `m${index}`, radius: 9 }))
    const placed = placeMembers(at, () => 12, { x: 0, y: 0 }, { x: 60, y: 0 }, members)
    expect(placed.size).toBe(20)
    const meanX = [...placed.values()].reduce((sum, point) => sum + point.x, 0) / placed.size
    expect(meanX).toBeGreaterThan(60)
    for (const point of placed.values()) {
      for (const fixed of at.values()) {
        expect(Math.hypot(point.x - fixed.x, point.y - fixed.y)).toBeGreaterThan(15)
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
