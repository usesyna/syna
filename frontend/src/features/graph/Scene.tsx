import { useId, useRef } from 'react'
import type { PointerEvent } from 'react'
import { EDGE_STYLE, shapeOf } from './model'
import type { EdgeType, GraphEdge, GraphNode } from './model'
import { NodeMark } from './NodeMark'
import type { Point } from './layout'

export function radiusOf(node: GraphNode, centerId: string | null | undefined): number {
  if (node.id === centerId) return 21
  if (node.degree !== null) return Math.min(20, 9 + 2.1 * Math.sqrt(node.degree))
  return 13
}

function ellipsis(text: string, max: number): string {
  return text.length > max ? `${text.slice(0, max - 1).trimEnd()}…` : text
}

interface SceneProps {
  nodes: GraphNode[]
  edges: GraphEdge[]
  at: Map<string, Point>
  centerId: string | null
  selectedId: string | null
  hoverId: string | null
  hiddenEdges: Set<EdgeType>
  /** The zoom of the view: small labels are left out when the graph is far away. */
  zoom: number
  /** Which nodes keep their label whatever the zoom. */
  labelled: Set<string>
  /** Ids of the nodes joined to the selected or hovered one, when something is highlighted. */
  highlight: Set<string> | null
  onSelect: (id: string) => void
  onExplore: (id: string) => void
  onHover: (id: string | null) => void
  onMove: (id: string, point: Point) => void
}

/** The nodes and edges of a neighbourhood or an overview, at the places a layout gave them. */
export function Scene({
  nodes,
  edges,
  at,
  centerId,
  selectedId,
  hoverId,
  hiddenEdges,
  zoom,
  labelled,
  highlight,
  onSelect,
  onExplore,
  onHover,
  onMove,
}: SceneProps) {
  const arrow = useId()
  const byId = new Map(nodes.map((node) => [node.id, node]))
  const focus = hoverId ?? selectedId
  const dragging = useRef<{ id: string; moved: boolean } | null>(null)

  function startDrag(event: PointerEvent, id: string) {
    if (event.button !== 0) return
    event.stopPropagation()
    dragging.current = { id, moved: false }
    ;(event.currentTarget as Element).setPointerCapture(event.pointerId)
  }
  function drag(event: PointerEvent) {
    const state = dragging.current
    if (!state) return
    const point = at.get(state.id)
    if (!point) return
    state.moved = true
    onMove(state.id, {
      x: point.x + event.movementX / zoom,
      y: point.y + event.movementY / zoom,
    })
  }
  function endDrag(event: PointerEvent, id: string) {
    const state = dragging.current
    dragging.current = null
    event.stopPropagation()
    if (state && !state.moved) onSelect(id)
  }

  return (
    <>
      <defs>
        <marker
          id={arrow}
          viewBox="0 0 8 8"
          refX="7"
          refY="4"
          markerWidth="7"
          markerHeight="7"
          orient="auto"
        >
          <path d="M0 0.8 L7 4 L0 7.2 Z" fill="var(--color-fg-subtle)" />
        </marker>
      </defs>
      <g aria-hidden>
        {edges.map((edge) => {
          if (hiddenEdges.has(edge.type)) return null
          const from = at.get(edge.source)
          const to = at.get(edge.target)
          const source = byId.get(edge.source)
          const target = byId.get(edge.target)
          if (!from || !to || !source || !target) return null
          const dx = to.x - from.x
          const dy = to.y - from.y
          const length = Math.hypot(dx, dy) || 1
          const r1 = radiusOf(source, centerId) + 2
          const r2 = radiusOf(target, centerId) + 5
          const style = EDGE_STYLE[edge.type]
          const touches = focus !== null && (edge.source === focus || edge.target === focus)
          return (
            <line
              key={`${edge.source}|${edge.target}|${edge.type}`}
              x1={from.x + (dx / length) * r1}
              y1={from.y + (dy / length) * r1}
              x2={to.x - (dx / length) * r2}
              y2={to.y - (dy / length) * r2}
              stroke="var(--color-fg-subtle)"
              strokeWidth={style.width}
              strokeDasharray={style.dash || undefined}
              strokeLinecap={style.cap}
              strokeOpacity={
                focus === null ? (edges.length > 60 ? 0.3 : 0.5) : touches ? 0.95 : 0.1
              }
              markerEnd={`url(#${arrow})`}
            />
          )
        })}
      </g>
      <g>
        {nodes.map((node) => {
          const point = at.get(node.id)
          if (!point) return null
          const radius = radiusOf(node, centerId)
          const isCenter = node.id === centerId
          const selected = node.id === selectedId
          const dim = highlight !== null && !highlight.has(node.id) && node.id !== focus
          const showLabel =
            labelled.has(node.id) || node.id === focus || nodes.length <= 48 || zoom >= 1
          return (
            <g
              key={node.id}
              data-node={node.id}
              transform={`translate(${point.x} ${point.y})`}
              opacity={dim ? 0.28 : 1}
              className="cursor-pointer"
              onPointerDown={(event) => startDrag(event, node.id)}
              onPointerMove={drag}
              onPointerUp={(event) => endDrag(event, node.id)}
              onDoubleClick={() => onExplore(node.id)}
              onPointerEnter={() => onHover(node.id)}
              onPointerLeave={() => onHover(null)}
            >
              <circle r={radius + 9} fill="transparent" />
              <NodeMark
                shape={shapeOf(node)}
                radius={radius}
                selected={selected}
                center={isCenter}
              />
              {showLabel ? (
                <text
                  y={radius + 15}
                  textAnchor="middle"
                  className="pointer-events-none font-text select-none"
                  fontSize={isCenter || selected ? 13 : labelled.has(node.id) ? 11.5 : 10.5}
                  fontWeight={isCenter || selected ? 650 : 500}
                  fill={
                    labelled.has(node.id) || node.id === focus
                      ? 'var(--color-fg)'
                      : 'var(--color-fg-muted)'
                  }
                  stroke="var(--color-surface)"
                  strokeWidth={4}
                  strokeLinejoin="round"
                  paintOrder="stroke"
                >
                  {ellipsis(node.label, isCenter ? 34 : 24)}
                </text>
              ) : null}
            </g>
          )
        })}
      </g>
    </>
  )
}
