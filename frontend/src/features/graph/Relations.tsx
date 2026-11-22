import { useTranslation } from 'react-i18next'
import { cn } from '@/lib/cn'
import { NodeGlyph } from './NodeMark'
import { shapeOf } from './model'
import type { GraphNode, Relation } from './model'

/** The neighbours of a node, grouped by how they are connected to it, each one a way to move on. */
export function Relations({
  relations,
  selectedId,
  onPick,
  className,
}: {
  relations: Relation[]
  selectedId?: string | null
  onPick: (node: GraphNode) => void
  className?: string
}) {
  const { t } = useTranslation('graph')
  return (
    <div className={cn('grid gap-4', className)}>
      {relations.map((relation) => (
        <section
          key={relation.key}
          aria-label={t(`relations.${relation.key.replace(':', '_') as 'links_out'}`)}
        >
          <h3 className="mb-1 flex items-baseline gap-2 text-xs font-semibold text-fg-subtle">
            {t(`relations.${relation.key.replace(':', '_') as 'links_out'}`)}
            <span className="font-medium tabular-nums">{relation.nodes.length}</span>
          </h3>
          <ul className="grid gap-px">
            {relation.nodes.map((node) => (
              <li key={node.id}>
                <button
                  type="button"
                  aria-current={node.id === selectedId ? 'true' : undefined}
                  onClick={() => onPick(node)}
                  className={cn(
                    'flex min-h-(--row-height) w-full cursor-pointer items-center gap-2 rounded-sm px-1.5 py-1 text-left text-sm font-medium text-fg-muted',
                    'transition-colors duration-(--duration-fast) hover:bg-glass-hover hover:text-fg focus-visible:shadow-focus focus-visible:outline-none',
                    'aria-[current=true]:bg-glass-selected aria-[current=true]:text-fg aria-[current=true]:shadow-lifted',
                  )}
                >
                  <NodeGlyph shape={shapeOf(node)} icon={node.icon} size={22} />
                  <span className="min-w-0 flex-1 truncate">{node.label}</span>
                </button>
              </li>
            ))}
          </ul>
        </section>
      ))}
    </div>
  )
}
