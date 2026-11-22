import {
  FileText,
  FolderClosed,
  Lightbulb,
  Plug,
  Presentation,
  Quote,
  UserRound,
} from 'lucide-react'
import type { LucideIcon } from 'lucide-react'
import type { NodeShape } from './model'

/** One hue per kind of node, from the identity palette, so that it holds in both themes. */
export const SHAPE_COLOR: Record<NodeShape, string> = {
  page: 'var(--identity-1)',
  whiteboard: 'var(--identity-4)',
  fact: 'var(--identity-2)',
  source: 'var(--identity-3)',
  connection: 'var(--identity-5)',
  person: 'var(--identity-6)',
  project: 'var(--color-fg-muted)',
}

const ICONS: Record<NodeShape, LucideIcon> = {
  page: FileText,
  whiteboard: Presentation,
  fact: Lightbulb,
  source: Quote,
  connection: Plug,
  person: UserRound,
  project: FolderClosed,
}

/** The outline of each kind, so that a node is told apart by its form and icon, not its colour. */
export function outline(shape: NodeShape, r: number): string {
  switch (shape) {
    case 'page': {
      const s = r * 0.92
      return roundedRect(-s, -s, s * 2, s * 2, r * 0.32)
    }
    case 'whiteboard':
      return `M0 ${-r * 1.18} L${r * 1.18} 0 L0 ${r * 1.18} L${-r * 1.18} 0 Z`
    case 'connection':
      return polygon(6, r * 1.08, Math.PI / 6)
    case 'project':
      return roundedRect(-r * 1.15, -r * 0.8, r * 2.3, r * 1.6, r * 0.4)
    case 'person':
    case 'fact':
    case 'source':
      return circle(r)
  }
}

function circle(r: number): string {
  return `M${-r} 0 a${r} ${r} 0 1 0 ${2 * r} 0 a${r} ${r} 0 1 0 ${-2 * r} 0 Z`
}

function roundedRect(x: number, y: number, w: number, h: number, c: number): string {
  return `M${x + c} ${y} H${x + w - c} Q${x + w} ${y} ${x + w} ${y + c} V${y + h - c} Q${x + w} ${y + h} ${x + w - c} ${y + h} H${x + c} Q${x} ${y + h} ${x} ${y + h - c} V${y + c} Q${x} ${y} ${x + c} ${y} Z`
}

function polygon(sides: number, r: number, turn: number): string {
  const points = Array.from({ length: sides }, (_, index) => {
    const angle = turn + (index / sides) * 2 * Math.PI
    return `${(Math.cos(angle) * r).toFixed(2)} ${(Math.sin(angle) * r).toFixed(2)}`
  })
  return `M${points.join(' L')} Z`
}

interface NodeMarkProps {
  shape: NodeShape
  radius: number
  emoji?: string | null
  selected?: boolean
  center?: boolean
}

/** The drawing of a node at the origin of its own group: its form, its icon and its ring. */
export function NodeMark({
  shape,
  radius,
  emoji,
  selected = false,
  center = false,
}: NodeMarkProps) {
  const Icon = ICONS[shape]
  const color = SHAPE_COLOR[shape]
  const icon = radius * 1.05
  return (
    <>
      {selected || center ? (
        <path
          d={outline(shape, radius + 5)}
          fill="none"
          stroke={selected ? 'var(--color-focus)' : color}
          strokeWidth={selected ? 2.2 : 1.2}
          strokeOpacity={selected ? 1 : 0.5}
          strokeDasharray={selected ? undefined : '2 3'}
        />
      ) : null}
      <path
        d={outline(shape, radius)}
        fill={`color-mix(in srgb, ${color} ${shape === 'source' ? 4 : 16}%, var(--color-surface))`}
        stroke={color}
        strokeWidth={shape === 'source' ? 2.4 : 1.6}
      />
      {emoji ? (
        <text
          fontSize={icon}
          fill="currentColor"
          textAnchor="middle"
          dominantBaseline="central"
          aria-hidden
        >
          {emoji}
        </text>
      ) : (
        <Icon
          x={-icon / 2}
          y={-icon / 2}
          size={icon}
          strokeWidth={1.9}
          stroke={color}
          aria-hidden
          className="pointer-events-none"
        />
      )}
    </>
  )
}

/** A small standalone drawing of a kind of node, for the legend and the panel. */
export function NodeGlyph({
  shape,
  size = 22,
  icon,
}: {
  shape: NodeShape
  size?: number
  icon?: string | null
}) {
  const r = size * 0.36
  return (
    <svg
      width={size}
      height={size}
      viewBox={`${-size / 2} ${-size / 2} ${size} ${size}`}
      aria-hidden
      className="shrink-0"
    >
      <NodeMark shape={shape} radius={r} emoji={icon} />
    </svg>
  )
}
