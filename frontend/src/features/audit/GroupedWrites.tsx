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
  return groupWrites(items, writerOf).map((group) => {
    const first = group.items[0]
    if (group.items.length === 1 || !group.writer) return children(first)
    const agent =
      group.writer.name || t(group.writer.assistant ? 'groups.assistant' : 'mcp.unknownClient')
    return (
      <WriteDisclosure
        key={first.id}
        label={t(`groups.${summary(group.items)}`, { agent, count: group.items.length })}
      >
        {group.items.map(children)}
      </WriteDisclosure>
    )
  })
}

function WriteDisclosure({ label, children }: { label: string; children: ReactNode }) {
  const [expanded, setExpanded] = useState(false)
  return (
    <li>
      <button
        type="button"
        aria-expanded={expanded}
        onClick={() => setExpanded(!expanded)}
        className="flex w-full items-center gap-2 rounded-sm px-1 py-2 text-left text-sm font-medium text-fg [overflow-wrap:anywhere] hover:bg-subtle focus-visible:outline-none focus-visible:shadow-focus"
      >
        <ChevronRight aria-hidden className={cn(iconSm, 'shrink-0', expanded && 'rotate-90')} />
        {label}
      </button>
      {expanded && <ol className="ml-2 border-l border-border pl-3">{children}</ol>}
    </li>
  )
}
