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
  eventKey = (item) => item.id,
  children,
}: {
  items: readonly T[]
  writerOf: (item: T) => Writer | null
  summary: (items: T[]) => Summary
  /** One write: an item that stands for its latest write only (a page) adds its time. */
  eventKey?: (item: T) => string
  children: (item: T) => ReactNode
}) {
  const { t } = useTranslation('audit')
  // Held here, by write: a refresh that adds a write to an open burst keeps it open.
  const [expanded, setExpanded] = useState<ReadonlySet<string>>(new Set())
  const groups = groupWrites(items, writerOf)
  const bursts = groups.filter((group) => group.writes.length > 1 && group.writer)
  // A burst keeps its key while any of its writes stays listed, whichever end it gains or
  // loses writes at: it is not mounted again, and keeps the focus inside it.
  const [keys, setKeys] = useState<ReadonlyMap<string, string>>(new Map())
  const keyed = new Map<string, string>()
  for (const group of bursts) {
    const ids = group.items.map(eventKey)
    const used = new Set(keyed.values())
    const known = ids.map((id) => keys.get(id)).find((key) => key && !used.has(key))
    const key = known ?? ids.find((id) => !used.has(id)) ?? ids[0]!
    for (const id of ids) keyed.set(id, key)
  }
  if ([...keyed].some(([id, key]) => keys.get(id) !== key)) setKeys(keyed)
  return groups.flatMap((group): ReactNode[] => {
    if (group.writes.length < 2 || !group.writer) return group.items.map(children)
    const agent =
      group.writer.label ||
      group.writer.name ||
      t(group.writer.assistant ? 'groups.assistant' : 'mcp.unknownClient')
    const ids = group.items.map(eventKey)
    const open = ids.some((id) => expanded.has(id))
    return [
      <WriteDisclosure
        key={keyed.get(ids[0]!)}
        label={t(`groups.${summary(group.writes)}`, { agent, count: group.writes.length })}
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
      </WriteDisclosure>,
    ]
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
