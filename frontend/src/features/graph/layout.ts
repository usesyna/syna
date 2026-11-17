import {
  forceCollide,
  forceLink,
  forceManyBody,
  forceRadial,
  forceSimulation,
  forceX,
  forceY,
} from 'd3-force'
import type { SimulationLinkDatum, SimulationNodeDatum } from 'd3-force'
import { depthsFrom } from './model'
import type { GraphEdge } from './model'

export interface Point {
  x: number
  y: number
}

interface Body extends SimulationNodeDatum {
  id: string
  radius: number
  depth: number
  /** The ring this body is held near, for a neighbourhood. */
  ring?: number
}

type Link = SimulationLinkDatum<Body>

function settle(simulation: ReturnType<typeof forceSimulation<Body>>, ticks: number) {
  simulation.stop()
  for (let tick = 0; tick < ticks; tick += 1) simulation.tick()
}

function positions(bodies: Body[]): Map<string, Point> {
  return new Map(bodies.map((body) => [body.id, { x: body.x ?? 0, y: body.y ?? 0 }]))
}

/**
 * Where to put a node and its neighbours: the centre in the middle, its neighbours on a ring
 * around it (those of one kind together), and the neighbours of neighbours on a wider one,
 * near the node they hang from. It is a fixed number of steps of a force simulation from a
 * fixed start, so the same graph always lands in the same place.
 */
export function layoutNeighbourhood(
  nodes: { id: string; radius: number; group?: string }[],
  edges: GraphEdge[],
  centerId: string,
): Map<string, Point> {
  const depth = depthsFrom(centerId, edges)
  const ordered = [...nodes].sort(
    (a, b) => (a.group ?? '').localeCompare(b.group ?? '') || a.id.localeCompare(b.id),
  )
  const first = ordered.filter((node) => depth.get(node.id) === 1)
  // Neighbours fill rings around the centre, a ring at a time, so that a hub with a hundred of them
  // stays a compact disc instead of one huge circle.
  const ringOf = new Map<string, number>()
  const angleOf = new Map<string, number>()
  let placed = 0
  let ringIndex = 0
  let ringOne = 130
  while (placed < first.length) {
    const radius = 130 + ringIndex * 62
    const capacity = Math.max(6, Math.floor((2 * Math.PI * radius) / 44))
    const members = first.slice(placed, placed + capacity)
    members.forEach((node, index) => {
      ringOf.set(node.id, radius)
      angleOf.set(
        node.id,
        (index / members.length) * 2 * Math.PI + ((ringIndex % 2) * Math.PI) / members.length,
      )
    })
    ringOne = radius
    placed += members.length
    ringIndex += 1
  }

  const parentOf = new Map<string, string>()
  for (const edge of edges) {
    for (const [from, to] of [
      [edge.source, edge.target],
      [edge.target, edge.source],
    ] as const) {
      if (depth.get(from) === 1 && depth.get(to) === 2 && !parentOf.has(to)) parentOf.set(to, from)
    }
  }
  const second = ordered.filter((node) => depth.get(node.id) === 2)
  const ringTwo = ringOne + Math.max(105, (second.length * 34) / (2 * Math.PI) - ringOne * 0.4)
  const siblings = new Map<string, number>()

  const bodies: Body[] = ordered.map((node) => {
    const level = depth.get(node.id) ?? 3
    let angle = angleOf.get(node.id) ?? 0
    if (level === 2) {
      const parent = parentOf.get(node.id)
      const count = parent ? (siblings.get(parent) ?? 0) : 0
      if (parent) siblings.set(parent, count + 1)
      angle = (angleOf.get(parent ?? '') ?? 0) + (count % 2 ? 1 : -1) * 0.12 * Math.ceil(count / 2)
    }
    const ring = level === 0 ? 0 : level === 1 ? (ringOf.get(node.id) ?? ringOne) : ringTwo
    return {
      id: node.id,
      radius: node.radius,
      depth: level,
      ring,
      x: Math.cos(angle) * ring,
      y: Math.sin(angle) * ring,
      ...(level === 0 ? { fx: 0, fy: 0 } : {}),
    }
  })
  const links: Link[] = edges
    .filter((edge) => depth.has(edge.source) && depth.has(edge.target))
    .map((edge) => ({ source: edge.source, target: edge.target }))

  const simulation = forceSimulation(bodies)
    .force(
      'link',
      forceLink<Body, Link>(links)
        .id((body) => body.id)
        .distance(120)
        .strength(0.08),
    )
    .force('charge', forceManyBody<Body>().strength(-140))
    .force(
      'collide',
      forceCollide<Body>().radius((body) => body.radius + 12),
    )
    .force(
      'ring',
      forceRadial<Body>(
        (body) => (body.depth <= 1 ? ringOne * Math.min(body.depth, 1) : ringTwo),
        0,
        0,
      ).strength((body) => (body.depth === 0 ? 0 : 0.85)),
    )
  settle(simulation, 240)
  return positions(bodies)
}

/** A plain force layout for a set of nodes with no centre, such as a project's overview. */
export function layoutOverview(
  nodes: { id: string; radius: number }[],
  edges: GraphEdge[],
): Map<string, Point> {
  const ordered = [...nodes].sort((a, b) => a.id.localeCompare(b.id))
  const known = new Set(ordered.map((node) => node.id))
  const bodies: Body[] = ordered.map((node, index) => {
    // A sunflower spiral: every node starts apart, in a fixed place.
    const angle = index * 2.399963
    const ring = 26 * Math.sqrt(index + 1)
    return {
      id: node.id,
      radius: node.radius,
      depth: 0,
      x: Math.cos(angle) * ring,
      y: Math.sin(angle) * ring,
    }
  })
  const links: Link[] = edges
    .filter((edge) => known.has(edge.source) && known.has(edge.target))
    .map((edge) => ({ source: edge.source, target: edge.target }))
  const simulation = forceSimulation(bodies)
    .force(
      'link',
      forceLink<Body, Link>(links)
        .id((body) => body.id)
        .distance(80)
        .strength(0.25),
    )
    .force('charge', forceManyBody<Body>().strength(-260))
    .force(
      'collide',
      forceCollide<Body>().radius((body) => body.radius + 14),
    )
    .force('x', forceX<Body>(0).strength(0.04))
    .force('y', forceY<Body>(0).strength(0.04))
  settle(simulation, 320)
  return positions(bodies)
}

/** Where to put the project bubbles: apart, and nearer the ones they are linked to. */
export function layoutBubbles(
  bubbles: { id: string; radius: number }[],
  bridges: { a: string; b: string; count: number }[],
): Map<string, Point> {
  const bodies: Body[] = bubbles.map((bubble, index) => {
    const angle = index * 2.399963
    const ring = 90 * Math.sqrt(index + 1)
    return {
      id: bubble.id,
      radius: bubble.radius,
      depth: 0,
      x: Math.cos(angle) * ring,
      y: Math.sin(angle) * ring,
    }
  })
  const known = new Set(bubbles.map((bubble) => bubble.id))
  const links: Link[] = bridges
    .filter((bridge) => known.has(bridge.a) && known.has(bridge.b))
    .map((bridge) => ({ source: bridge.a, target: bridge.b }))
  const radius = new Map(bubbles.map((bubble) => [bubble.id, bubble.radius]))
  const simulation = forceSimulation(bodies)
    .force(
      'link',
      forceLink<Body, Link>(links)
        .id((body) => body.id)
        .distance((link) => {
          const source = link.source as Body
          const target = link.target as Body
          return (radius.get(source.id) ?? 0) + (radius.get(target.id) ?? 0) + 70
        })
        .strength(0.12),
    )
    .force('charge', forceManyBody<Body>().strength(-60))
    .force(
      'collide',
      forceCollide<Body>()
        .radius((body) => body.radius + 24)
        .strength(1),
    )
    .force('x', forceX<Body>(0).strength(0.05))
    .force('y', forceY<Body>(0).strength(0.05))
  settle(simulation, 300)
  return positions(bodies)
}

/** The box holding every point and its radius: what the view fits itself to. */
export function boundsOf(
  points: Map<string, Point>,
  radius: (id: string) => number,
): { x: number; y: number; width: number; height: number } {
  let minX = Infinity
  let minY = Infinity
  let maxX = -Infinity
  let maxY = -Infinity
  for (const [id, point] of points) {
    const r = radius(id)
    minX = Math.min(minX, point.x - r)
    minY = Math.min(minY, point.y - r)
    maxX = Math.max(maxX, point.x + r)
    maxY = Math.max(maxY, point.y + r)
  }
  if (!Number.isFinite(minX)) return { x: -100, y: -100, width: 200, height: 200 }
  return { x: minX, y: minY, width: maxX - minX, height: maxY - minY }
}
