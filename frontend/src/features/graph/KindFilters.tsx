import { useTranslation } from 'react-i18next'
import { cn } from '@/lib/cn'
import { formatNumber } from '@/lib/format'
import { NodeGlyph } from './NodeMark'
import type { NodeCategory, NodeShape } from './model'

const GLYPH: Record<NodeCategory, NodeShape> = {
  page: 'page',
  database: 'page',
  whiteboard: 'whiteboard',
  fact: 'fact',
  source: 'source',
  connection: 'connection',
  person: 'person',
}

/** One switch for each kind of node in the graph, with how many there are: on, it is drawn. */
export function KindFilters({
  counts,
  hidden,
  onToggle,
}: {
  counts: { category: NodeCategory; count: number }[]
  hidden: Set<NodeCategory>
  onToggle: (category: NodeCategory) => void
}) {
  const { t, i18n } = useTranslation('graph')
  if (counts.length < 2) return null
  return (
    <ul
      aria-label={t('filters.label')}
      className="glass pointer-events-auto flex flex-wrap gap-0.5 rounded-lg p-1"
      onPointerDown={(event) => event.stopPropagation()}
    >
      {counts.map(({ category, count }) => {
        const off = hidden.has(category)
        return (
          <li key={category}>
            <button
              type="button"
              aria-pressed={!off}
              aria-label={t('filters.toggle', { name: t(`filters.${category}`) })}
              onClick={() => onToggle(category)}
              className={cn(
                'flex cursor-pointer items-center gap-1.5 rounded-sm py-0.5 pr-2 pl-1 text-xs text-fg-muted',
                'transition-colors duration-(--duration-fast) hover:bg-glass-hover hover:text-fg',
                'focus-visible:shadow-focus focus-visible:outline-none',
                off && 'text-fg-subtle line-through opacity-60',
              )}
            >
              <NodeGlyph shape={GLYPH[category]} size={18} />
              <span>{t(`filters.${category}`)}</span>
              <span className="text-fg-subtle tabular-nums">
                {formatNumber(count, i18n.language)}
              </span>
            </button>
          </li>
        )
      })}
    </ul>
  )
}
