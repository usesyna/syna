import { ChevronRight } from 'lucide-react'
import { useState } from 'react'
import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { iconSm } from '@/components/ui/icon'
import { cn } from '@/lib/cn'
import { groupWrites } from './groupWrites'
import type { Writer } from './groupWrites'
import type { auditWriteSummary } from './describe'

type Summary = ReturnType<typeof auditWriteSummary> | 'facts' | 'versions'

export function GroupedWrites<T extends { id: string }>({
  items,
  writerOf,
  summary,
  children,
}: {
  items: readonly T[]
  writerOf: (item: T) => Writer | null
  summary: (items: T[]) => Summary
  children: (item: T) => ReactNode
}) {
  const { t } = useTranslation('audit')
  // Held here, by event: a refresh that adds a write to an open burst keeps it open.
  const [expanded, setExpanded] = useState<ReadonlySet<string>>(new Set())
  return groupWrites(items, writerOf).map((group) => {
    const first = group.items[0]
    if (group.items.length === 1 || !group.writer) return children(first)
    const agent =
      group.writer.name || t(group.writer.assistant ? 'groups.assistant' : 'mcp.unknownClient')
    const ids = group.items.map((item) => item.id)
    const open = ids.some((id) => expanded.has(id))
    return (
      <WriteDisclosure
        // The oldest write: newer ones arrive on top of a burst without remounting it.
        key={ids.at(-1)}
        label={t(`groups.${summary(group.items)}`, { agent, count: group.items.length })}
        expanded={open}
        onToggle={() =>
          setExpanded((current) => {
            const next = new Set(current)
            for (const id of ids) {
              if (open) next.delete(id)
              else next.add(id)
            }
            return next
          })
        }
      >
        {group.items.map(children)}
      </WriteDisclosure>
    )
  })
}

function WriteDisclosure({
  label,
  expanded,
  onToggle,
  children,
}: {
  label: string
  expanded: boolean
  onToggle: () => void
  children: ReactNode
}) {
  return (
    <li>
      <button
        type="button"
        aria-expanded={expanded}
        onClick={onToggle}
        className="flex w-full items-center gap-2 rounded-sm px-1 py-2 text-left text-sm font-medium text-fg [overflow-wrap:anywhere] hover:bg-subtle focus-visible:outline-none focus-visible:shadow-focus"
      >
        <ChevronRight aria-hidden className={cn(iconSm, 'shrink-0', expanded && 'rotate-90')} />
        {label}
      </button>
      {expanded && <ol className="ml-2 border-l border-border pl-3">{children}</ol>}
    </li>
  )
}
