import { Tag } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { AutoExtractedBadge } from '@/components/ui/Badge'
import { Tooltip } from '@/components/ui/Tooltip'
import type { Workspace } from '@/api/hooks'
import { cn } from '@/lib/cn'
import { useRules } from './api'
import { ruleName } from './sentence'

/**
 * What rules wrote on a memory item, where people read it: the summary,
 * marked as automatic, and the labels as quiet tags. A label in the list of a
 * labelling rule says which rule may have added it.
 */
export function ItemResults({
  workspace,
  item,
}: {
  workspace: Workspace
  item: { summary: string | null; labels: string[] }
}) {
  const { t } = useTranslation('automations')
  const rules = useRules(workspace.id).data ?? []
  if (!item.summary && item.labels.length === 0) return null
  const labelling = rules.filter((rule) => rule.action.type === 'classify')
  const ruleFor = (label: string) =>
    labelling.find(
      (rule) =>
        rule.action.type === 'classify' &&
        rule.action.labels.some((value) => value.toLocaleLowerCase() === label.toLocaleLowerCase()),
    )
  return (
    <div className="grid gap-3">
      {item.labels.length ? (
        <ul aria-label={t('results.labels')} className="flex flex-wrap items-center gap-1.5">
          {item.labels.map((label) => {
            const rule = ruleFor(label)
            const tag = (
              <span
                className={cn(
                  'inline-flex h-6 items-center gap-1 rounded-xs px-2 text-xs font-medium text-fg-muted',
                  rule ? 'border border-dashed border-border-control' : 'bg-muted',
                )}
              >
                <Tag aria-hidden className="size-3 text-fg-subtle" />
                {label}
                {rule ? (
                  <span className="sr-only">
                    {t('results.byRule', { name: ruleName(rule, t) })}
                  </span>
                ) : null}
              </span>
            )
            return (
              <li key={label}>
                {rule ? (
                  <Tooltip content={t('results.byRule', { name: ruleName(rule, t) })}>
                    <span tabIndex={0} className="rounded-xs">
                      {tag}
                    </span>
                  </Tooltip>
                ) : (
                  tag
                )}
              </li>
            )
          })}
        </ul>
      ) : null}
      {item.summary ? (
        <section
          aria-labelledby="item-summary"
          className="grid gap-1.5 rounded-md border border-dashed border-border-control px-3.5 py-3"
        >
          <div className="flex flex-wrap items-center gap-2">
            <h3 id="item-summary" className="text-xs font-semibold text-fg-subtle">
              {t('results.summary')}
            </h3>
            <AutoExtractedBadge />
          </div>
          <p className="text-md leading-relaxed text-fg">{item.summary}</p>
        </section>
      ) : null}
    </div>
  )
}
