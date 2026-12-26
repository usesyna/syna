import { GitCompareArrows } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { Button } from '@/components/ui/Button'
import { ItemLevel } from '@/features/memories/marks'
import { paths } from '@/lib/paths'
import { statement, wording } from './contradictions'
import type { Contradiction } from './contradictions'

/** A pair of facts or sources that disagree, as the Inbox previews it before the comparison opens. */
export function ContradictionPreview({
  pair,
  workspaceSlug,
  personal = false,
}: {
  pair: Contradiction
  workspaceSlug: string
  personal?: boolean
}) {
  const { t } = useTranslation('review')
  const context = wording(pair)
  return (
    <section aria-labelledby="pair-preview" className="grid gap-4 p-4 sm:p-6">
      <header>
        <p className="flex items-center gap-1.5 text-xs font-semibold text-warning-text">
          <GitCompareArrows aria-hidden className="size-4" />
          {t('contradictions.inbox.title')}
        </p>
        <h2
          id="pair-preview"
          className="mt-2 font-display text-xl leading-snug font-semibold tracking-heading"
        >
          {t(`contradictions.relation.${pair.relation}`, { context })}
        </h2>
        <p className="mt-1 max-w-(--measure) text-sm text-fg-muted">
          {pair.reason || t(`contradictions.reason.${pair.relation}`, { context })}
        </p>
      </header>
      <div className="grid gap-3 sm:grid-cols-2">
        {pair.facts.map((fact, index) => (
          <div key={fact.item.id} className="rounded-md border border-border bg-surface px-4 py-3">
            <p className="flex items-center gap-1.5 text-xs text-fg-subtle">
              <span className="font-semibold text-fg-muted">
                {t('contradictions.fact', { number: index + 1, context })}
              </span>
              {personal ? null : (
                <ItemLevel rank={fact.item.level_rank} workspaceId={pair.workspace_id} />
              )}
            </p>
            <p className="mt-1.5 line-clamp-4 text-sm font-medium text-fg">{statement(fact)}</p>
            {fact.passage ? (
              <p className="mt-1 line-clamp-4 text-sm text-fg-muted">{fact.passage}</p>
            ) : null}
          </div>
        ))}
      </div>
      <div>
        <Button asChild size="sm" variant="primary">
          <Link to={`${paths.review(workspaceSlug)}/contradictions?case=${pair.id}`}>
            <GitCompareArrows aria-hidden />
            {t('contradictions.inbox.open')}
          </Link>
        </Button>
      </div>
    </section>
  )
}
