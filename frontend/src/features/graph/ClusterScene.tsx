import { useTranslation } from 'react-i18next'
import { formatNumber } from '@/lib/format'
import type { ProjectBubble } from './model'
import type { Point } from './layout'

export function bubbleRadius(bubble: ProjectBubble): number {
  return Math.min(150, 54 + 13 * Math.sqrt(bubble.total))
}

/** The words for what a bubble holds, by node type and kind. */
export function useKindLabel() {
  const { t, i18n } = useTranslation('graph')
  return (type: string, kind: string, count: number): string => {
    const known = KINDS[`${type}:${kind}`]
    const formatted = formatNumber(count, i18n.language)
    return known
      ? t(`kinds.${known}`, { count, formatted })
      : t('kinds.other', { count, formatted })
  }
}

const KINDS: Record<string, 'doc' | 'database' | 'row' | 'whiteboard' | 'fact' | 'source'> = {
  'page:doc': 'doc',
  'page:database': 'database',
  'page:row': 'row',
  'whiteboard:whiteboard': 'whiteboard',
  'item:fact': 'fact',
  'item:source': 'source',
}

interface ClusterSceneProps {
  bubbles: ProjectBubble[]
  at: Map<string, Point>
  bridges: { a: string; b: string; count: number }[]
  selectedId: string | null
  onSelect: (id: string) => void
  onOpen: (id: string) => void
}

/**
 * The first thing the graph shows: a bubble for each project, sized by what it holds, with
 * the links between projects drawn behind them. Opening a bubble shows what is inside.
 */
export function ClusterScene({
  bubbles,
  at,
  bridges,
  selectedId,
  onSelect,
  onOpen,
}: ClusterSceneProps) {
  const { t, i18n } = useTranslation('graph')
  const kindLabel = useKindLabel()
  return (
    <>
      <g aria-hidden>
        {bridges.map((bridge) => {
          const a = at.get(bridge.a)
          const b = at.get(bridge.b)
          if (!a || !b) return null
          const mx = (a.x + b.x) / 2
          const my = (a.y + b.y) / 2
          const bend = 0.12
          return (
            <path
              key={`${bridge.a}|${bridge.b}`}
              d={`M${a.x} ${a.y} Q${mx - (b.y - a.y) * bend} ${my + (b.x - a.x) * bend} ${b.x} ${b.y}`}
              fill="none"
              stroke="var(--color-fg-subtle)"
              strokeOpacity={0.4}
              strokeWidth={1.2 + Math.sqrt(bridge.count) * 1.4}
              strokeLinecap="round"
            />
          )
        })}
      </g>
      {bubbles.map((bubble) => {
        const point = at.get(bubble.id)
        if (!point) return null
        const r = bubbleRadius(bubble)
        const selected = bubble.id === selectedId
        const rows = bubble.parts.slice(0, r >= 80 ? 3 : 0)
        return (
          <g
            key={bubble.id}
            data-node={bubble.id}
            transform={`translate(${point.x} ${point.y})`}
            className="cursor-pointer"
            onPointerUp={(event) => {
              event.stopPropagation()
              onSelect(bubble.id)
            }}
            onDoubleClick={() => onOpen(bubble.id)}
          >
            <circle
              r={r}
              style={{
                filter:
                  'drop-shadow(0 10px 16px color-mix(in srgb, var(--identity-1) 22%, transparent))',
              }}
              fill="color-mix(in srgb, var(--identity-1) 11%, var(--color-surface))"
              stroke={selected ? 'var(--color-focus)' : 'var(--identity-1)'}
              strokeWidth={selected ? 3 : 1.6}
            />
            <circle
              r={r - 7}
              fill="none"
              stroke="var(--identity-1)"
              strokeOpacity={0.22}
              strokeDasharray="2 5"
            />
            <text
              y={rows.length ? -12 - rows.length * 4 : -3}
              textAnchor="middle"
              className="pointer-events-none font-display select-none"
              fontSize={r >= 80 ? 19 : 15}
              fontWeight={700}
              fill="var(--color-fg)"
            >
              {bubble.name.length > 20 ? `${bubble.name.slice(0, 19)}…` : bubble.name}
            </text>
            <text
              y={rows.length ? 6 - rows.length * 4 : 15}
              textAnchor="middle"
              className="pointer-events-none font-text select-none"
              fontSize={12}
              fill="var(--color-fg-muted)"
            >
              {t('overview.items', {
                count: bubble.total,
                formatted: formatNumber(bubble.total, i18n.language),
              })}
            </text>
            {rows.map((part, index) => (
              <text
                key={`${part.type}:${part.kind}`}
                y={24 - rows.length * 4 + index * 15}
                textAnchor="middle"
                className="pointer-events-none font-text select-none"
                fontSize={11}
                fill="var(--color-fg-subtle)"
              >
                {kindLabel(part.type, part.kind, part.count)}
              </text>
            ))}
          </g>
        )
      })}
    </>
  )
}
