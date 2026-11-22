import { useTranslation } from 'react-i18next'
import { cn } from '@/lib/cn'
import { formatNumber } from '@/lib/format'
import { useKindLabel } from './ClusterScene'
import { NodeGlyph } from './NodeMark'
import { Relations } from './Relations'
import { shapeOf } from './model'
import type { GraphNode, ProjectBubble, Relation } from './model'

const rowClasses = cn(
  'flex min-h-11 w-full cursor-pointer items-center gap-3 border-b border-border py-2 text-left',
  'transition-colors duration-(--duration-fast) hover:bg-subtle focus-visible:shadow-focus focus-visible:outline-none',
)

/** On a phone the graph is a list: projects, then what is in one, then what is around an item. */
export function GraphList({
  bubbles,
  nodes,
  center,
  relations,
  onOpenProject,
  onPick,
}: {
  bubbles: ProjectBubble[] | null
  nodes: GraphNode[] | null
  center: GraphNode | null
  relations: Relation[]
  onOpenProject: (id: string) => void
  onPick: (node: GraphNode) => void
}) {
  const { t, i18n } = useTranslation('graph')
  const kindLabel = useKindLabel()
  if (bubbles) {
    return (
      <section aria-label={t('list.projects')} className="px-4 pb-24">
        <ul>
          {bubbles.map((bubble) => (
            <li key={bubble.id}>
              <button type="button" className={rowClasses} onClick={() => onOpenProject(bubble.id)}>
                <NodeGlyph shape="project" size={28} />
                <span className="min-w-0 flex-1">
                  <span className="block truncate font-semibold text-fg">{bubble.name}</span>
                  <span className="block truncate text-xs text-fg-subtle">
                    {bubble.parts
                      .slice(0, 3)
                      .map((part) => kindLabel(part.type, part.kind, part.count))
                      .join(' · ')}
                  </span>
                </span>
                <span className="text-sm text-fg-subtle tabular-nums">
                  {formatNumber(bubble.total, i18n.language)}
                </span>
              </button>
            </li>
          ))}
        </ul>
      </section>
    )
  }
  if (center) {
    return (
      <section aria-label={center.label} className="px-4 pb-24">
        <button
          type="button"
          className={cn(rowClasses, 'border-b-0 pt-1')}
          onClick={() => onPick(center)}
        >
          <NodeGlyph shape={shapeOf(center)} icon={center.icon} size={34} />
          <span className="min-w-0 flex-1">
            <span className="block text-xs text-fg-subtle">{t('list.centre')}</span>
            <span className="block font-display text-lg leading-snug font-semibold [overflow-wrap:anywhere]">
              {center.label}
            </span>
          </span>
        </button>
        <Relations relations={relations} onPick={onPick} className="mt-3" />
      </section>
    )
  }
  return (
    <section aria-label={t('list.mostConnected')} className="px-4 pb-24">
      <ul>
        {(nodes ?? []).map((node) => (
          <li key={node.id}>
            <button type="button" className={rowClasses} onClick={() => onPick(node)}>
              <NodeGlyph shape={shapeOf(node)} icon={node.icon} size={26} />
              <span className="min-w-0 flex-1 truncate font-medium text-fg">{node.label}</span>
              <span className="text-xs text-fg-subtle">{t(`shapes.${shapeOf(node)}`)}</span>
            </button>
          </li>
        ))}
      </ul>
    </section>
  )
}
