import type { Schemas } from '@/api/client'

export type GraphNode = Schemas['GraphNode']
export type GraphEdge = Schemas['GraphEdge']
export type GraphCluster = Schemas['GraphCluster']
export type NodeType = Schemas['NodeType']
export type EdgeType = Schemas['EdgeType']

export const EDGE_TYPES: EdgeType[] = [
  'links',
  'cites',
  'evidence',
  'parent',
  'imported_by',
  'authored_by',
]

/**
 * How each kind of edge is drawn. The dash pattern, not the colour, tells them apart, so the
 * graph reads the same in grayscale and for anyone who cannot tell its colours.
 */
export const EDGE_STYLE: Record<EdgeType, { dash: string; width: number; cap: 'butt' | 'round' }> =
  {
    links: { dash: '', width: 1.7, cap: 'butt' },
    cites: { dash: '7 4', width: 1.5, cap: 'butt' },
    evidence: { dash: '0.1 5', width: 2.2, cap: 'round' },
    parent: { dash: '13 3 2 3', width: 1.7, cap: 'butt' },
    imported_by: { dash: '3 3', width: 1.3, cap: 'butt' },
    authored_by: { dash: '0.1 3.5', width: 1.4, cap: 'round' },
  }

/** What a node is, as far as how it looks: facts and sources are both memory items. */
export type NodeShape =
  'page' | 'whiteboard' | 'fact' | 'source' | 'connection' | 'person' | 'project'

export function shapeOf(node: Pick<GraphNode, 'type' | 'kind'>): NodeShape {
  if (node.type === 'item') return node.kind === 'fact' ? 'fact' : 'source'
  return node.type
}

export function nodeKey(node: Pick<GraphNode, 'type' | 'ref_id'>): string {
  return `${node.type}:${node.ref_id}`
}

/** `page:<uuid>` for a page, a whiteboard or a memory item: what the app can show on its own. */
export function graphNodeId(type: NodeType, id: string): string {
  return `${type}:${id}`
}

export function edgeKey(edge: GraphEdge): string {
  return `${edge.source}|${edge.target}|${edge.type}`
}

/** The pages of a growing neighbourhood or overview, merged without repeating a node or an edge. */
export function mergePages<T extends { nodes: GraphNode[]; edges: GraphEdge[] }>(
  pages: T[],
): { nodes: GraphNode[]; edges: GraphEdge[] } {
  const nodes = new Map<string, GraphNode>()
  const edges = new Map<string, GraphEdge>()
  for (const page of pages) {
    for (const node of page.nodes) if (!nodes.has(node.id)) nodes.set(node.id, node)
    for (const edge of page.edges) edges.set(edgeKey(edge), edge)
  }
  // An edge to a node the reader was not given is dropped: nothing is drawn for what is hidden.
  return {
    nodes: [...nodes.values()],
    edges: [...edges.values()].filter((edge) => nodes.has(edge.source) && nodes.has(edge.target)),
  }
}

/** Hops from the centre, over edges in either direction. Unreachable nodes are left out. */
export function depthsFrom(centerId: string, edges: GraphEdge[]): Map<string, number> {
  const adjacent = new Map<string, string[]>()
  for (const edge of edges) {
    adjacent.set(edge.source, [...(adjacent.get(edge.source) ?? []), edge.target])
    adjacent.set(edge.target, [...(adjacent.get(edge.target) ?? []), edge.source])
  }
  const depth = new Map([[centerId, 0]])
  const queue = [centerId]
  for (let index = 0; index < queue.length; index += 1) {
    const current = queue[index]!
    for (const next of adjacent.get(current) ?? []) {
      if (depth.has(next)) continue
      depth.set(next, depth.get(current)! + 1)
      queue.push(next)
    }
  }
  return depth
}

/** The ids joined to a node by an edge, either way. */
export function neighboursOf(id: string, edges: GraphEdge[]): Set<string> {
  const found = new Set<string>()
  for (const edge of edges) {
    if (edge.source === id) found.add(edge.target)
    else if (edge.target === id) found.add(edge.source)
  }
  return found
}

/** One way of being connected to the centre: an edge type, and which way it points. */
export interface Relation {
  key: `${EdgeType}:${'out' | 'in'}`
  type: EdgeType
  direction: 'out' | 'in'
  nodes: GraphNode[]
}

/** The neighbours of a node grouped by how they are connected to it, for the panel and the list. */
export function relationsOf(id: string, nodes: GraphNode[], edges: GraphEdge[]): Relation[] {
  const byId = new Map(nodes.map((node) => [node.id, node]))
  const groups = new Map<Relation['key'], Relation>()
  for (const edge of edges) {
    const out = edge.source === id
    if (!out && edge.target !== id) continue
    const other = byId.get(out ? edge.target : edge.source)
    if (!other) continue
    const key = `${edge.type}:${out ? 'out' : 'in'}` as const
    const group = groups.get(key) ?? {
      key,
      type: edge.type,
      direction: out ? 'out' : 'in',
      nodes: [],
    }
    if (!group.nodes.some((node) => node.id === other.id)) group.nodes.push(other)
    groups.set(key, group)
  }
  const order = (relation: Relation) =>
    EDGE_TYPES.indexOf(relation.type) * 2 + (relation.direction === 'out' ? 0 : 1)
  return [...groups.values()].sort((a, b) => order(a) - order(b))
}

type Point = { x: number; y: number }

/**
 * The neighbour to move to when an arrow key is pressed: among `candidates`, the one whose
 * direction from `from` is closest to the arrow's, within about 60 degrees of it. Nothing when
 * no candidate lies that way.
 */
export function stepTowards(
  from: Point,
  candidates: { id: string; x: number; y: number }[],
  arrow: 'ArrowUp' | 'ArrowDown' | 'ArrowLeft' | 'ArrowRight',
): string | null {
  const wanted = { ArrowUp: [0, -1], ArrowDown: [0, 1], ArrowLeft: [-1, 0], ArrowRight: [1, 0] }[
    arrow
  ]
  let best: { id: string; score: number } | null = null
  for (const candidate of candidates) {
    const dx = candidate.x - from.x
    const dy = candidate.y - from.y
    const distance = Math.hypot(dx, dy)
    if (distance === 0) continue
    const cosine = (dx * wanted[0]! + dy * wanted[1]!) / distance
    if (cosine < 0.5) continue
    // Mostly the direction, a little the distance, so the nearest of two aligned ones wins.
    const score = cosine - distance / 10_000
    if (!best || score > best.score) best = { id: candidate.id, score }
  }
  return best?.id ?? null
}

/** The projects of the overview, with how many things each holds by kind, biggest first. */
export interface ProjectBubble {
  id: string
  name: string
  total: number
  parts: { type: NodeType; kind: string; count: number }[]
}

export function bubblesOf(clusters: GraphCluster[]): ProjectBubble[] {
  const projects = new Map<string, ProjectBubble>()
  for (const cluster of clusters) {
    const bubble = projects.get(cluster.project_id) ?? {
      id: cluster.project_id,
      name: cluster.project_name,
      total: 0,
      parts: [],
    }
    bubble.total += cluster.count
    bubble.parts.push({ type: cluster.node_type, kind: cluster.kind, count: cluster.count })
    projects.set(cluster.project_id, bubble)
  }
  for (const bubble of projects.values()) bubble.parts.sort((a, b) => b.count - a.count)
  return [...projects.values()].sort((a, b) => b.total - a.total || a.name.localeCompare(b.name))
}

/** How many links join each pair of projects, among the nodes of the overview. */
export function bridgesOf(
  nodes: GraphNode[],
  edges: GraphEdge[],
): { a: string; b: string; count: number }[] {
  const project = new Map(nodes.map((node) => [node.id, node.project_id]))
  const counts = new Map<string, { a: string; b: string; count: number }>()
  for (const edge of edges) {
    const a = project.get(edge.source)
    const b = project.get(edge.target)
    if (!a || !b || a === b) continue
    const [first, second] = a < b ? [a, b] : [b, a]
    const key = `${first}|${second}`
    const entry = counts.get(key) ?? { a: first, b: second, count: 0 }
    entry.count += 1
    counts.set(key, entry)
  }
  return [...counts.values()]
}

/** What the filters of the graph show or hide: the kinds of node, with databases apart from pages. */
export type NodeCategory =
  'page' | 'database' | 'whiteboard' | 'fact' | 'source' | 'connection' | 'person'

export const CATEGORIES: NodeCategory[] = [
  'page',
  'database',
  'whiteboard',
  'fact',
  'source',
  'connection',
  'person',
]

export function categoryOf(node: Pick<GraphNode, 'type' | 'kind'>): NodeCategory {
  if (node.type === 'page') return node.kind === 'doc' ? 'page' : 'database'
  const shape = shapeOf(node)
  return shape === 'project' ? 'page' : shape
}

/** How many loaded nodes there are of each category, in the order of {@link CATEGORIES}. */
export function categoryCounts(nodes: GraphNode[]): { category: NodeCategory; count: number }[] {
  const counts = new Map<NodeCategory, number>()
  for (const node of nodes) {
    const category = categoryOf(node)
    counts.set(category, (counts.get(category) ?? 0) + 1)
  }
  return CATEGORIES.filter((category) => counts.has(category)).map((category) => ({
    category,
    count: counts.get(category)!,
  }))
}

/**
 * The graph without the hidden categories and edge types. A node left without any edge goes too,
 * unless it is in `keep` (the centre of a neighbourhood).
 */
export function filterGraph(
  nodes: GraphNode[],
  edges: GraphEdge[],
  hidden: Set<NodeCategory>,
  hiddenEdges: Set<EdgeType>,
  keep: Set<string> = new Set(),
): { nodes: GraphNode[]; edges: GraphEdge[] } {
  const shown = new Set(
    nodes
      .filter((node) => keep.has(node.id) || !hidden.has(categoryOf(node)))
      .map((node) => node.id),
  )
  const kept = edges.filter(
    (edge) => !hiddenEdges.has(edge.type) && shown.has(edge.source) && shown.has(edge.target),
  )
  const joined = new Set(kept.flatMap((edge) => [edge.source, edge.target]))
  return {
    nodes: nodes.filter((node) => shown.has(node.id) && (keep.has(node.id) || joined.has(node.id))),
    edges: kept,
  }
}

/** The leaves of a hub drawn as one node until it is opened: "62 items from GitHub". */
export interface GroupNode {
  /** `group:<id of the hub>`. */
  id: string
  hubId: string
  members: GraphNode[]
  /** The kind most of the members are, for the drawing. */
  shape: NodeShape
  /** The edge drawn between the hub and the group: the one most members have, the same way. */
  edge: GraphEdge
}

/** A hub folds its leaves when it has more than this many. */
export const GROUP_THRESHOLD = 8

export function groupId(hubId: string): string {
  return `group:${hubId}`
}

export function isGroupId(id: string): boolean {
  return id.startsWith('group:')
}

/**
 * Leaves (nodes with a single neighbour) folded into one node per hub, for every hub with more than
 * `threshold` of them that is not in `open`. Only what was given is counted: the graph holds
 * nothing the reader cannot read, so neither does a group.
 *
 * Returns the nodes and edges left to draw (a group's edge in place of its members'), the groups,
 * and the group each folded node is in.
 */
export function groupLeaves(
  nodes: GraphNode[],
  edges: GraphEdge[],
  {
    open = new Set<string>(),
    threshold = GROUP_THRESHOLD,
  }: { open?: Set<string>; threshold?: number } = {},
): {
  nodes: GraphNode[]
  edges: GraphEdge[]
  groups: GroupNode[]
  groupOf: Map<string, string>
} {
  const neighbours = new Map<string, Set<string>>()
  for (const edge of edges) {
    if (edge.source === edge.target) continue
    for (const [from, to] of [
      [edge.source, edge.target],
      [edge.target, edge.source],
    ] as const) {
      const near = neighbours.get(from) ?? new Set<string>()
      near.add(to)
      neighbours.set(from, near)
    }
  }
  const byId = new Map(nodes.map((node) => [node.id, node]))
  const leavesOf = new Map<string, string[]>()
  for (const node of nodes) {
    const near = neighbours.get(node.id)
    if (!near || near.size !== 1) continue
    const hub = [...near][0]!
    // Two nodes joined only to each other are a pair, not a hub and its leaf.
    if ((neighbours.get(hub)?.size ?? 0) <= 1) continue
    leavesOf.set(hub, [...(leavesOf.get(hub) ?? []), node.id])
  }
  const groupOf = new Map<string, string>()
  const groups: GroupNode[] = []
  for (const [hubId, leaves] of [...leavesOf].sort(([a], [b]) => a.localeCompare(b))) {
    if (leaves.length <= threshold || open.has(hubId) || !byId.has(hubId)) continue
    const id = groupId(hubId)
    const members = leaves.map((leaf) => byId.get(leaf)!)
    for (const member of members) groupOf.set(member.id, id)
    groups.push({
      id,
      hubId,
      members,
      shape: mostCommon(members.map((member) => shapeOf(member))),
      edge: { source: id, target: hubId, type: 'links' },
    })
  }
  const votes = new Map<string, string[]>()
  const kept: GraphEdge[] = []
  for (const edge of edges) {
    const fromGroup = groupOf.get(edge.source)
    const toGroup = groupOf.get(edge.target)
    if (!fromGroup && !toGroup) {
      kept.push(edge)
      continue
    }
    const group = (fromGroup ?? toGroup)!
    votes.set(group, [...(votes.get(group) ?? []), `${fromGroup ? 'out' : 'in'}|${edge.type}`])
  }
  for (const group of groups) {
    const [direction, type] = mostCommon(votes.get(group.id) ?? ['out|links']).split('|') as [
      'out' | 'in',
      EdgeType,
    ]
    group.edge =
      direction === 'out'
        ? { source: group.id, target: group.hubId, type }
        : { source: group.hubId, target: group.id, type }
    kept.push(group.edge)
  }
  return { nodes: nodes.filter((node) => !groupOf.has(node.id)), edges: kept, groups, groupOf }
}

function mostCommon<T extends string>(values: T[]): T {
  const counts = new Map<T, number>()
  for (const value of values) counts.set(value, (counts.get(value) ?? 0) + 1)
  let best = values[0]!
  for (const [value, count] of counts) {
    const top = counts.get(best)!
    if (count > top || (count === top && value < best)) best = value
  }
  return best
}

/** Accents and case set aside, to find a node by a part of its name. */
export function normalized(text: string): string {
  return text.normalize('NFD').replace(/\p{M}/gu, '').toLowerCase()
}

/** The nodes whose label holds the query: those starting with it first, then the most connected. */
export function findNodes(nodes: GraphNode[], query: string, limit = 6): GraphNode[] {
  const wanted = normalized(query.trim())
  if (!wanted) return []
  return nodes
    .flatMap((node) => {
      const at = normalized(node.label).indexOf(wanted)
      return at < 0 ? [] : [{ node, rank: at === 0 ? 0 : 1 }]
    })
    .sort(
      (a, b) =>
        a.rank - b.rank ||
        (b.node.degree ?? 0) - (a.node.degree ?? 0) ||
        a.node.label.localeCompare(b.node.label),
    )
    .slice(0, limit)
    .map((hit) => hit.node)
}
