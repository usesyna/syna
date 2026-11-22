import { useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react'
import type { MouseEvent, PointerEvent } from 'react'
import { ICON_PATHS } from './glyphs'
import { ellipsis, labelFontSize, labelPriority, placeLabels } from './labels'
import type { LabelBox } from './labels'
import type { Point } from './layout'
import { EDGE_STYLE, shapeOf } from './model'
import type { GraphEdge, GraphNode, GroupNode, NodeShape } from './model'
import { outline } from './NodeMark'
import type { ViewApi } from './Viewport'

export function radiusOf(node: GraphNode, centerId: string | null | undefined): number {
  if (node.id === centerId) return 21
  if (node.degree !== null) return Math.min(26, 8 + 2.2 * Math.sqrt(node.degree))
  return 13
}

/** A group grows with what it holds, a little. */
export function groupRadius(group: GroupNode): number {
  return Math.min(30, 13 + 2 * Math.sqrt(group.members.length))
}

/**
 * Why a canvas: an overview holds a few thousand nodes and edges. As SVG every pan and zoom
 * repainted thousands of elements (frames of a quarter of a second at 1,600 nodes); one canvas
 * redraws only what is in view, in a few milliseconds, with the same forms, icons and lines.
 */
interface SceneProps {
  nodes: GraphNode[]
  groups: GroupNode[]
  edges: GraphEdge[]
  at: Map<string, Point>
  view: ViewApi
  centerId: string | null
  selectedId: string | null
  hoverId: string | null
  /** Ids of the nodes joined to the selected or hovered one, when something is highlighted. */
  highlight: Set<string> | null
  /** Nodes whose label shows at any zoom: hubs, the near ones of a neighbourhood. */
  prominent: Set<string>
  labelOf: (id: string) => string
  onSelect: (id: string) => void
  onOpenGroup: (id: string) => void
  onExplore: (id: string) => void
  onHover: (id: string | null) => void
  onMove: (id: string, point: Point) => void
}

interface Mark {
  id: string
  shape: NodeShape
  radius: number
  degree: number
  group: GroupNode | null
  icon?: string | null
}

interface Palette {
  shapes: Record<NodeShape, string>
  surface: string
  fg: string
  muted: string
  subtle: string
  focus: string
  font: string
}

const SHAPE_TOKENS: Record<NodeShape, string> = {
  page: '--identity-1',
  whiteboard: '--identity-4',
  fact: '--identity-2',
  source: '--identity-3',
  connection: '--identity-5',
  person: '--identity-6',
  project: '--color-fg-muted',
}

function readPalette(element: Element): Palette {
  const style = getComputedStyle(element)
  const token = (name: string) => style.getPropertyValue(name).trim()
  return {
    shapes: Object.fromEntries(
      Object.entries(SHAPE_TOKENS).map(([shape, name]) => [shape, token(name)]),
    ) as Record<NodeShape, string>,
    surface: token('--color-surface'),
    fg: token('--color-fg'),
    muted: token('--color-fg-muted'),
    subtle: token('--color-fg-subtle'),
    focus: token('--color-focus'),
    font: token('--font-text') || 'sans-serif',
  }
}

const outlines = new Map<string, Path2D>()
function outlinePath(shape: NodeShape, radius: number): Path2D {
  const r = Math.round(radius * 2) / 2
  const key = `${shape}:${r}`
  let path = outlines.get(key)
  if (!path) {
    path = new Path2D(outline(shape, r))
    outlines.set(key, path)
  }
  return path
}

const icons = new Map<NodeShape, Path2D[]>()
function iconPaths(shape: NodeShape): Path2D[] {
  let paths = icons.get(shape)
  if (!paths) {
    paths = ICON_PATHS[shape].map((d) => new Path2D(d))
    icons.set(shape, paths)
  }
  return paths
}

const widths = new Map<string, number>()
function measure(context: CanvasRenderingContext2D, font: string, text: string): number {
  const key = `${font}|${text}`
  let width = widths.get(key)
  if (width === undefined) {
    context.font = font
    width = context.measureText(text).width
    if (widths.size > 20_000) widths.clear()
    widths.set(key, width)
  }
  return width
}

/** The nodes and edges of a neighbourhood or an overview, drawn on a canvas at the places given. */
export function Scene(props: SceneProps) {
  const canvas = useRef<HTMLCanvasElement>(null)
  const palette = useRef<Palette | null>(null)
  const latest = useRef(props)
  const marks = useRef<Mark[]>([])
  const drag = useRef<{ id: string; moved: boolean; x: number; y: number } | null>(null)
  const frame = useRef(0)
  const [, setTheme] = useState(0)

  const { nodes, groups, centerId } = props
  const markItems = useMemo<Mark[]>(
    () => [
      ...groups.map((group) => ({
        id: group.id,
        shape: group.shape,
        radius: groupRadius(group),
        degree: group.members.length,
        group,
      })),
      ...nodes.map((node) => ({
        id: node.id,
        shape: shapeOf(node),
        radius: radiusOf(node, centerId),
        degree: node.degree ?? 0,
        group: null,
        icon: node.icon,
      })),
    ],
    [nodes, groups, centerId],
  )

  useLayoutEffect(() => {
    latest.current = props
    marks.current = markItems
  })

  // The colours follow the theme and the palette of the instance, as the rest of the page does.
  useEffect(() => {
    const element = canvas.current
    if (!element) return
    const refresh = () => {
      palette.current = readPalette(element)
      setTheme((current) => current + 1)
    }
    refresh()
    const observer = new MutationObserver(refresh)
    observer.observe(document.documentElement, { attributes: true, subtree: false })
    const scheme = window.matchMedia('(prefers-color-scheme: dark)')
    scheme.addEventListener('change', refresh)
    return () => {
      observer.disconnect()
      scheme.removeEventListener('change', refresh)
    }
  }, [])

  function draw() {
    const element = canvas.current
    const colors = palette.current
    const context = element?.getContext('2d')
    if (!element || !context || !colors) return
    const p = latest.current
    const { k, x: tx, y: ty, width, height } = p.view
    const ratio = window.devicePixelRatio || 1
    if (element.width !== Math.round(width * ratio)) element.width = Math.round(width * ratio)
    if (element.height !== Math.round(height * ratio)) element.height = Math.round(height * ratio)
    context.setTransform(1, 0, 0, 1, 0, 0)
    context.clearRect(0, 0, element.width, element.height)
    context.setTransform(ratio * k, 0, 0, ratio * k, ratio * tx, ratio * ty)

    // What is in view, in drawing units, with a margin for the large nodes.
    const left = -tx / k - 40
    const top = -ty / k - 40
    const right = (width - tx) / k + 40
    const bottom = (height - ty) / k + 40
    const inView = (point: Point) =>
      point.x > left && point.x < right && point.y > top && point.y < bottom

    const wanted = p.hoverId ?? p.selectedId
    const focus = wanted && p.at.has(wanted) ? wanted : null
    const radius = new Map(marks.current.map((mark) => [mark.id, mark.radius]))
    // Lines stay about as thick on screen when zoomed out, so that they do not vanish.
    const thin = Math.max(1, 0.9 / k)

    // Edges, one batch per line style and emphasis.
    const batches = new Map<string, { edge: GraphEdge; from: Point; to: Point }[]>()
    for (const edge of p.edges) {
      const from = p.at.get(edge.source)
      const to = p.at.get(edge.target)
      if (!from || !to) continue
      if (
        (from.x < left && to.x < left) ||
        (from.x > right && to.x > right) ||
        (from.y < top && to.y < top) ||
        (from.y > bottom && to.y > bottom)
      )
        continue
      const state =
        focus === null ? 'rest' : edge.source === focus || edge.target === focus ? 'on' : 'off'
      const key = `${edge.type}|${state}`
      const batch = batches.get(key) ?? []
      batch.push({ edge, from, to })
      batches.set(key, batch)
    }
    const restAlpha = p.edges.length > 400 ? 0.22 : p.edges.length > 60 ? 0.32 : 0.5
    for (const [key, batch] of batches) {
      const [type, state] = key.split('|') as [GraphEdge['type'], 'rest' | 'on' | 'off']
      const style = EDGE_STYLE[type]
      context.globalAlpha = state === 'on' ? 0.95 : state === 'off' ? 0.07 : restAlpha
      context.strokeStyle = colors.subtle
      context.fillStyle = colors.subtle
      context.lineWidth = style.width * thin
      context.lineCap = style.cap
      context.setLineDash(style.dash ? style.dash.split(' ').map((n) => Number(n) * thin) : [])
      const arrows = state === 'on' || k >= 0.7
      const heads: [number, number, number][] = []
      context.beginPath()
      for (const { edge, from, to } of batch) {
        const dx = to.x - from.x
        const dy = to.y - from.y
        const length = Math.hypot(dx, dy) || 1
        const r1 = (radius.get(edge.source) ?? 10) + 2
        const r2 = (radius.get(edge.target) ?? 10) + (arrows ? 5 * thin : 2)
        if (length <= r1 + r2) continue
        const ex = to.x - (dx / length) * r2
        const ey = to.y - (dy / length) * r2
        context.moveTo(from.x + (dx / length) * r1, from.y + (dy / length) * r1)
        context.lineTo(ex, ey)
        if (arrows) heads.push([ex, ey, Math.atan2(dy, dx)])
      }
      context.stroke()
      if (heads.length) {
        context.setLineDash([])
        context.beginPath()
        const size = 6 * thin
        for (const [hx, hy, angle] of heads) {
          const cos = Math.cos(angle)
          const sin = Math.sin(angle)
          context.moveTo(hx + cos * size * 0.9, hy + sin * size * 0.9)
          context.lineTo(hx - sin * size * 0.45, hy + cos * size * 0.45)
          context.lineTo(hx + sin * size * 0.45, hy - cos * size * 0.45)
          context.closePath()
        }
        context.fill()
      }
    }
    context.setLineDash([])
    context.globalAlpha = 1

    // Nodes.
    const visible: Mark[] = []
    for (const mark of marks.current) {
      const point = p.at.get(mark.id)
      if (!point || !inView(point)) continue
      visible.push(mark)
      const dim = p.highlight !== null && !p.highlight.has(mark.id) && mark.id !== focus
      const alpha = dim ? 0.25 : 1
      const color = colors.shapes[mark.shape]
      const { radius: r } = mark
      context.save()
      context.translate(point.x, point.y)
      context.globalAlpha = alpha
      if (mark.group) {
        // A group is a small stack of its kind, with how many it holds.
        for (const shift of [r * 0.36, r * 0.18]) {
          context.save()
          context.translate(shift, -shift)
          const behind = outlinePath(mark.shape, r)
          context.fillStyle = colors.surface
          context.fill(behind)
          context.globalAlpha = alpha * 0.55
          context.strokeStyle = color
          context.lineWidth = 1.4
          context.stroke(behind)
          context.restore()
        }
      }
      const path = outlinePath(mark.shape, r)
      context.fillStyle = colors.surface
      context.fill(path)
      context.globalAlpha = alpha * (mark.shape === 'source' && !mark.group ? 0.05 : 0.16)
      context.fillStyle = color
      context.fill(path)
      context.globalAlpha = alpha
      context.strokeStyle = color
      context.lineWidth = mark.shape === 'source' ? 2.4 : 1.6
      context.stroke(path)
      if (mark.id === p.selectedId || mark.id === p.centerId) {
        const ring = outlinePath(mark.shape, r + 5)
        context.strokeStyle = mark.id === p.selectedId ? colors.focus : color
        context.lineWidth = mark.id === p.selectedId ? 2.2 : 1.2
        context.globalAlpha = mark.id === p.selectedId ? 1 : 0.5
        if (mark.id !== p.selectedId) context.setLineDash([2, 3])
        context.stroke(ring)
        context.setLineDash([])
        context.globalAlpha = alpha
      }
      if (mark.group) {
        context.fillStyle = color
        context.font = `650 ${Math.round(r * 0.72)}px ${colors.font}`
        context.textAlign = 'center'
        context.textBaseline = 'middle'
        context.fillText(String(mark.group.members.length), 0, r * 0.05)
      } else if (r * k >= 6 && mark.icon) {
        context.fillStyle = colors.fg
        context.font = `${Math.round(r * 1.05)}px ${colors.font}`
        context.textAlign = 'center'
        context.textBaseline = 'middle'
        context.fillText(mark.icon, 0, 0)
      } else if (r * k >= 6) {
        const size = r * 1.05
        context.translate(-size / 2, -size / 2)
        context.scale(size / 24, size / 24)
        context.strokeStyle = color
        context.lineWidth = 1.9
        context.lineCap = 'round'
        context.lineJoin = 'round'
        for (const icon of iconPaths(mark.shape)) context.stroke(icon)
      }
      context.restore()
    }

    // Labels, in screen space: the ones that matter most first, never two on each other.
    context.setTransform(ratio, 0, 0, ratio, 0, 0)
    const near = p.highlight && focus ? p.highlight : null
    const labelContext = {
      zoom: k,
      focusId: focus,
      selectedId: p.selectedId,
      centerId: p.centerId,
      near,
    }
    const boxes: (LabelBox & { text: string; font: string; size: number; strong: boolean })[] = []
    for (const mark of visible) {
      const priority = labelPriority(
        { id: mark.id, degree: mark.degree, prominent: p.prominent.has(mark.id) || !!mark.group },
        labelContext,
      )
      if (priority === null) continue
      const point = p.at.get(mark.id)!
      const strong = priority >= 1_000_000
      const size = labelFontSize(k, mark.id === focus || mark.id === p.centerId)
      const font = `${strong ? 600 : 500} ${size}px ${colors.font}`
      const text = ellipsis(p.labelOf(mark.id), mark.id === focus ? 48 : 30)
      const textWidth = measure(context, font, text)
      const sx = point.x * k + tx
      const sy = point.y * k + ty + mark.radius * k + 4
      boxes.push({
        id: mark.id,
        x: sx - textWidth / 2 - 2,
        y: sy,
        width: textWidth + 4,
        height: size + 4,
        priority,
        text,
        font,
        size,
        strong,
      })
    }
    const placed = placeLabels(boxes, { width, height })
    context.textAlign = 'center'
    context.textBaseline = 'top'
    context.lineJoin = 'round'
    context.lineWidth = 4
    context.strokeStyle = colors.surface
    for (const box of boxes) {
      if (!placed.has(box.id)) continue
      const dim = p.highlight !== null && !p.highlight.has(box.id) && box.id !== focus
      context.globalAlpha = dim ? 0.4 : 1
      context.font = box.font
      context.fillStyle = box.strong ? colors.fg : colors.muted
      const cx = box.x + box.width / 2
      context.strokeText(box.text, cx, box.y + 2)
      context.fillText(box.text, cx, box.y + 2)
    }
    context.globalAlpha = 1
  }

  // Drawn again after every change, once per frame at most.
  useEffect(() => {
    cancelAnimationFrame(frame.current)
    frame.current = requestAnimationFrame(draw)
    return () => cancelAnimationFrame(frame.current)
  })

  function hit(event: PointerEvent | MouseEvent): { id: string; world: Point } | null {
    const element = canvas.current
    if (!element) return null
    const box = element.getBoundingClientRect()
    const { k, x, y } = latest.current.view
    const world = {
      x: (event.clientX - box.left - x) / k,
      y: (event.clientY - box.top - y) / k,
    }
    const slack = 3 / k
    for (let index = marks.current.length - 1; index >= 0; index -= 1) {
      const mark = marks.current[index]!
      const point = latest.current.at.get(mark.id)
      if (!point) continue
      if (Math.hypot(point.x - world.x, point.y - world.y) <= mark.radius + slack) {
        return { id: mark.id, world }
      }
    }
    return null
  }

  function onPointerDown(event: PointerEvent<HTMLCanvasElement>) {
    if (event.button !== 0) return
    const found = hit(event)
    // Not on a node: the viewport pans.
    if (!found) return
    event.stopPropagation()
    drag.current = { id: found.id, moved: false, x: event.clientX, y: event.clientY }
    event.currentTarget.setPointerCapture(event.pointerId)
  }

  function onPointerMove(event: PointerEvent<HTMLCanvasElement>) {
    const state = drag.current
    if (state) {
      if (!state.moved && Math.hypot(event.clientX - state.x, event.clientY - state.y) < 4) return
      state.moved = true
      const element = canvas.current!
      const box = element.getBoundingClientRect()
      const { k, x, y } = latest.current.view
      latest.current.onMove(state.id, {
        x: (event.clientX - box.left - x) / k,
        y: (event.clientY - box.top - y) / k,
      })
      return
    }
    if (event.buttons) return
    const found = hit(event)?.id ?? null
    event.currentTarget.style.cursor = found ? 'pointer' : ''
    if (found !== latest.current.hoverId) latest.current.onHover(found)
  }

  function onPointerUp(event: PointerEvent<HTMLCanvasElement>) {
    const state = drag.current
    drag.current = null
    if (!state) return
    event.stopPropagation()
    if (state.moved) return
    const mark = marks.current.find((item) => item.id === state.id)
    if (mark?.group) latest.current.onOpenGroup(mark.id)
    else latest.current.onSelect(state.id)
  }

  return (
    <canvas
      ref={canvas}
      data-surface="canvas"
      aria-hidden
      className="absolute inset-0"
      style={{ width: props.view.width, height: props.view.height }}
      onPointerDown={onPointerDown}
      onPointerMove={onPointerMove}
      onPointerUp={onPointerUp}
      onPointerLeave={() => {
        if (!drag.current && latest.current.hoverId) latest.current.onHover(null)
      }}
      onDoubleClick={(event) => {
        const found = hit(event)
        if (found && !found.id.startsWith('group:')) latest.current.onExplore(found.id)
      }}
    />
  )
}
