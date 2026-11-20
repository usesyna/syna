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

/** Room between two packed parts of the graph. */
const PACK_GAP = 64
/** Room under a node for its label, when measuring a part. */
const LABEL_ROOM = 22

/** The connected parts of a graph, biggest first, ties broken by their first id. */
export function componentsOf(ids: string[], edges: GraphEdge[]): string[][] {
  const parent = new Map(ids.map((id) => [id, id]))
  const find = (id: string): string => {
    let root = id
    while (parent.get(root) !== root) root = parent.get(root)!
    let current = id
    while (current !== root) {
      const next = parent.get(current)!
      parent.set(current, root)
      current = next
    }
    return root
  }
  for (const edge of edges) {
    if (!parent.has(edge.source) || !parent.has(edge.target)) continue
    const a = find(edge.source)
    const b = find(edge.target)
    if (a !== b) parent.set(a < b ? b : a, a < b ? a : b)
  }
  const parts = new Map<string, string[]>()
  for (const id of [...ids].sort()) {
    const root = find(id)
    parts.set(root, [...(parts.get(root) ?? []), id])
  }
  return [...parts.values()].sort((a, b) => b.length - a.length || a[0]!.localeCompare(b[0]!))
}

/** One connected part laid out on its own, around its own middle. */
function layoutPart(
  ids: string[],
  radius: Map<string, number>,
  edges: GraphEdge[],
): Map<string, Point> {
  if (ids.length === 1) return new Map([[ids[0]!, { x: 0, y: 0 }]])
  const inside = new Set(ids)
  const links = edges.filter((edge) => inside.has(edge.source) && inside.has(edge.target))
  const degree = new Map<string, number>()
  const adjacent = new Map<string, string[]>()
  for (const edge of links) {
    for (const [from, to] of [
      [edge.source, edge.target],
      [edge.target, edge.source],
    ] as const) {
      degree.set(from, (degree.get(from) ?? 0) + 1)
      adjacent.set(from, [...(adjacent.get(from) ?? []), to])
    }
  }
  if (ids.length === 2) {
    const [a, b] = ids as [string, string]
    const half = (radius.get(a)! + radius.get(b)! + 46) / 2
    return new Map([
      [a, { x: -half, y: 0 }],
      [b, { x: half, y: 0 }],
    ])
  }
  // Start from the most connected node outwards, on a sunflower spiral: hubs in the middle,
  // what hangs from them nearby, every node apart and always in the same place.
  const byDegree = [...ids].sort(
    (a, b) => (degree.get(b) ?? 0) - (degree.get(a) ?? 0) || a.localeCompare(b),
  )
  const order: string[] = []
  const seen = new Set<string>()
  for (const start of byDegree) {
    if (seen.has(start)) continue
    seen.add(start)
    const queue = [start]
    for (let index = 0; index < queue.length; index += 1) {
      const current = queue[index]!
      order.push(current)
      const next = (adjacent.get(current) ?? [])
        .filter((id) => !seen.has(id))
        .sort((a, b) => (degree.get(b) ?? 0) - (degree.get(a) ?? 0) || a.localeCompare(b))
      for (const id of next) {
        seen.add(id)
        queue.push(id)
      }
    }
  }
  const bodies: Body[] = order.map((id, index) => {
    const angle = index * 2.399963
    const ring = 30 * Math.sqrt(index + 0.5)
    return {
      id,
      radius: radius.get(id)!,
      depth: 0,
      x: Math.cos(angle) * ring,
      y: Math.sin(angle) * ring,
    }
  })
  const size = bodies.length
  const simulation = forceSimulation(bodies)
    .force(
      'link',
      forceLink<Body, Link>(links.map((edge) => ({ source: edge.source, target: edge.target })))
        .id((body) => body.id)
        .distance((link) => {
          const source = link.source as Body
          const target = link.target as Body
          const branch = Math.min(degree.get(source.id) ?? 1, degree.get(target.id) ?? 1) > 1
          return source.radius + target.radius + (branch ? 58 : 26)
        }),
    )
    .force(
      'charge',
      forceManyBody<Body>()
        .strength((body) => -(30 + body.radius * 8))
        .theta(0.9)
        .distanceMax(700),
    )
    // A light pull to the middle keeps the part round instead of stretched.
    .force('x', forceX<Body>(0).strength(size > 60 ? 0.035 : 0.06))
    .force('y', forceY<Body>(0).strength(size > 60 ? 0.035 : 0.06))
  // A large part cools faster; nodes are kept apart only once the shape has formed, which
  // costs half as much and ends the same.
  const ticks = size > 600 ? 160 : 300
  simulation.alphaDecay(1 - Math.pow(0.001, 1 / ticks))
  settle(simulation, Math.round(ticks * 0.6))
  simulation.force(
    'collide',
    forceCollide<Body>()
      .radius((body) => body.radius + 8)
      .strength(0.9)
      .iterations(2),
  )
  for (let tick = Math.round(ticks * 0.6); tick < ticks; tick += 1) simulation.tick()
  return positions(bodies)
}

/**
 * The places of `boxes` in rows, the tallest first, each row centred, the whole about `aspect`
 * times as wide as it is tall. Returns the top left corner of each box, in the order given.
 */
export function packBoxes(
  boxes: { width: number; height: number }[],
  aspect = 1.6,
  gap = PACK_GAP,
): Point[] {
  const order = boxes.map((_, index) => index).sort((a, b) => boxes[b]!.height - boxes[a]!.height)
  const area = boxes.reduce((sum, box) => sum + (box.width + gap) * (box.height + gap), 0)
  const widest = Math.max(0, ...boxes.map((box) => box.width))
  const rowWidth = Math.max(widest, Math.sqrt(area * aspect))
  const rows: { indices: number[]; width: number; height: number }[] = []
  let row = { indices: [] as number[], width: 0, height: 0 }
  for (const index of order) {
    const box = boxes[index]!
    if (row.indices.length > 0 && row.width + gap + box.width > rowWidth) {
      rows.push(row)
      row = { indices: [], width: 0, height: 0 }
    }
    row.width += (row.indices.length > 0 ? gap : 0) + box.width
    row.height = Math.max(row.height, box.height)
    row.indices.push(index)
  }
  if (row.indices.length > 0) rows.push(row)
  const placed: Point[] = boxes.map(() => ({ x: 0, y: 0 }))
  let y = 0
  for (const current of rows) {
    let x = (rowWidth - current.width) / 2
    for (const index of current.indices) {
      const box = boxes[index]!
      // Shorter boxes sit in the middle of their row.
      placed[index] = { x, y: y + (current.height - box.height) / 2 }
      x += box.width + gap
    }
    y += current.height + gap
  }
  return placed
}

/**
 * A force layout for a set of nodes with no centre, such as a project's overview. Each connected
 * part is laid out on its own and the parts are packed side by side in rows, the largest first,
 * so that islands line up instead of drifting around. A fixed number of steps from a fixed start:
 * the same graph always lands in the same place, and nothing moves once it is drawn.
 */
export function layoutOverview(
  nodes: { id: string; radius: number }[],
  edges: GraphEdge[],
  aspect = 1.6,
): Map<string, Point> {
  const radius = new Map(nodes.map((node) => [node.id, node.radius]))
  const parts = componentsOf(
    nodes.map((node) => node.id),
    edges,
  )
  const laid = parts.map((ids) => {
    const points = layoutPart(ids, radius, edges)
    const box = boundsOf(points, (id) => radius.get(id) ?? 0)
    // A little more room below, where the labels go.
    return { points, box: { ...box, height: box.height + LABEL_ROOM } }
  })
  const corners = packBoxes(
    laid.map((part) => part.box),
    aspect,
  )
  const at = new Map<string, Point>()
  laid.forEach((part, index) => {
    const corner = corners[index]!
    for (const [id, point] of part.points) {
      at.set(id, { x: point.x - part.box.x + corner.x, y: point.y - part.box.y + corner.y })
    }
  })
  // The whole drawing around the origin.
  const whole = boundsOf(at, (id) => radius.get(id) ?? 0)
  const dx = whole.x + whole.width / 2
  const dy = whole.y + whole.height / 2
  for (const [id, point] of at) at.set(id, { x: point.x - dx, y: point.y - dy })
  return at
}

/**
 * Where the members of a group go when it is opened: a compact disc beyond the group, away from
 * its hub, nudged so that they do not cover what is already drawn. Nothing else moves.
 */
export function placeMembers(
  at: Map<string, Point>,
  radius: (id: string) => number,
  hub: Point,
  group: Point,
  members: { id: string; radius: number }[],
): Map<string, Point> {
  const dx = group.x - hub.x
  const dy = group.y - hub.y
  const length = Math.hypot(dx, dy) || 1
  const direction = length > 1 ? { x: dx / length, y: dy / length } : { x: 1, y: 0 }
  const largest = Math.max(...members.map((member) => member.radius))
  const spacing = 2 * largest + 12
  const disc = (spacing * Math.sqrt(members.length)) / 1.8
  const middle = { x: group.x + direction.x * disc * 0.6, y: group.y + direction.y * disc * 0.6 }
  const ordered = [...members].sort((a, b) => a.id.localeCompare(b.id))
  const free: Body[] = ordered.map((member, index) => {
    const angle = index * 2.399963
    const ring = spacing * 0.56 * Math.sqrt(index + 0.5)
    return {
      id: member.id,
      radius: member.radius,
      depth: 1,
      x: middle.x + Math.cos(angle) * ring,
      y: middle.y + Math.sin(angle) * ring,
    }
  })
  const reach = disc * 2 + 160
  const fixed: Body[] = [...at]
    .filter(([, point]) => Math.hypot(point.x - middle.x, point.y - middle.y) < reach)
    .map(([id, point]) => ({
      id,
      radius: radius(id),
      depth: 0,
      x: point.x,
      y: point.y,
      fx: point.x,
      fy: point.y,
    }))
  const simulation = forceSimulation([...fixed, ...free])
    .force(
      'collide',
      forceCollide<Body>()
        .radius((body) => body.radius + 7)
        .strength(0.8),
    )
    .force(
      'x',
      forceX<Body>(middle.x).strength((body) => (body.depth === 1 ? 0.06 : 0)),
    )
    .force(
      'y',
      forceY<Body>(middle.y).strength((body) => (body.depth === 1 ? 0.06 : 0)),
    )
  settle(simulation, 90)
  return positions(free)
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
