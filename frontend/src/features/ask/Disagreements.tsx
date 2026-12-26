import { ArrowRight, Check, GitCompareArrows } from 'lucide-react'
import { useId } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { useWorkspaces } from '@/api/hooks'
import { iconSm, iconXs } from '@/components/ui/icon'
import { usePeopleNames } from '@/features/memories/api'
import { useCurrentWorkspace } from '@/features/shell/WorkspaceContext'
import { cn } from '@/lib/cn'
import { formatDate } from '@/lib/format'
import { paths } from '@/lib/paths'
import { sourceTitle } from './answer'
import type { AskDisagreement, AskSource } from './api'
import { useSourceDate, useSourceTargets } from './sourceLinks'
import { SourceNumber } from './Sources'

interface Props {
  disagreements: AskDisagreement[]
  /** The sources of the answer, by number. */
  sources: ReadonlyMap<number, AskSource>
  onOpen: (source: AskSource) => void
}

/**
 * Two sources of an answer that say different things, above the answer: what each says, when
 * and who wrote it, and where it is decided. The answer itself never chooses between them.
 */
export function Disagreements({ disagreements, sources, onOpen }: Props) {
  const shown = disagreements.filter((entry) =>
    entry.sides.every((side) => sources.has(side.number)),
  )
  if (!shown.length) return null
  return (
    <div className="mb-3 grid gap-2">
      {shown.map((entry) => (
        <Disagreement
          key={entry.sides.map((side) => side.number).join('-')}
          entry={entry}
          sources={sources}
          onOpen={onOpen}
        />
      ))}
    </div>
  )
}

const linkClasses =
  'rounded-xs underline-offset-2 hover:underline focus-visible:shadow-focus focus-visible:outline-none'

function Disagreement({
  entry,
  sources,
  onOpen,
}: Omit<Props, 'disagreements'> & { entry: AskDisagreement }) {
  const { t } = useTranslation('ask')
  const titleId = useId()
  const workspace = useCurrentWorkspace()
  const workspaces = useWorkspaces()
  const names = usePeopleNames(workspace)
  const dateOf = useSourceDate()
  const { target } = useSourceTargets()
  // The answer may come from another workspace than the one in the address.
  const home = sources.get(entry.sides[0]!.number)?.workspace_id
  const slug = workspaces.find((item) => item.id === home)?.slug ?? workspace.slug
  const view = entry.decided ? 'view=decisions&' : ''
  const review = entry.contradiction_id
    ? `${paths.review(slug)}/contradictions?${view}case=${entry.contradiction_id}`
    : null

  return (
    <section
      aria-labelledby={titleId}
      className="overflow-hidden rounded-md border border-border-strong bg-surface text-sm"
    >
      <h3
        id={titleId}
        className="flex items-center gap-2 px-3 pt-2.5 leading-snug font-semibold text-fg"
      >
        <GitCompareArrows
          aria-hidden
          className={cn(iconSm, 'shrink-0', entry.decided ? 'text-fg-subtle' : 'text-warning-text')}
        />
        {t('disagreement.title')}
      </h3>
      <ul className="divide-y divide-border px-3 py-1">
        {entry.sides.map((side) => {
          const source = sources.get(side.number)!
          const title = sourceTitle(source) || t('sources.untitled')
          const opens = target(source)
          const author =
            (side.author?.user_id && names.get(side.author.user_id)) || side.author?.name
          return (
            <li key={side.number} className="grid grid-cols-[auto_minmax(0,1fr)] gap-x-2 py-2">
              <span className="pt-0.5">
                <SourceNumber value={side.number} />
              </span>
              <div className="min-w-0">
                {side.quote ? (
                  <p className="wrap-anywhere text-fg">
                    <q>{side.quote}</q>
                  </p>
                ) : null}
                <p className="mt-0.5 flex flex-wrap gap-x-1.5 text-xs text-fg-muted">
                  {opens.kind === 'link' ? (
                    <Link to={opens.href} className={cn(linkClasses, 'font-medium wrap-anywhere')}>
                      {title}
                    </Link>
                  ) : opens.kind === 'panel' ? (
                    <button
                      type="button"
                      aria-haspopup="dialog"
                      onClick={() => onOpen(source)}
                      className={cn(
                        linkClasses,
                        'cursor-pointer text-left font-medium wrap-anywhere',
                      )}
                    >
                      {title}
                    </button>
                  ) : (
                    <span className="font-medium wrap-anywhere">{title}</span>
                  )}
                  <span aria-hidden>·</span>
                  <span>{dateOf(source) ?? t('disagreement.noDate')}</span>
                  {author ? (
                    <>
                      <span aria-hidden>·</span>
                      <span>{author}</span>
                    </>
                  ) : null}
                </p>
                {side.holds_when ? (
                  <p className="mt-0.5 text-xs text-fg-muted">
                    {t('disagreement.holdsWhen', { when: side.holds_when })}
                  </p>
                ) : null}
              </div>
            </li>
          )
        })}
      </ul>
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1 border-t border-border bg-subtle px-3 py-2 text-xs text-fg-muted">
        {entry.decided ? <Check aria-hidden className={cn(iconXs, 'text-secondary-text')} /> : null}
        <p className="min-w-0 flex-1 basis-48">
          <State entry={entry} />
        </p>
        {review && (entry.can_decide || entry.decided) ? (
          <Link
            to={review}
            className={cn(
              linkClasses,
              'inline-flex min-h-(--control-xs) items-center gap-1 font-semibold text-secondary-text',
            )}
          >
            {entry.decided ? t('disagreement.seeDecision') : t('disagreement.decide')}
            <ArrowRight aria-hidden className={iconXs} />
          </Link>
        ) : null}
      </div>
    </section>
  )
}

/** Whether someone said which one is right, and what. */
function State({ entry }: { entry: AskDisagreement }) {
  const { t, i18n } = useTranslation('ask')
  if (!entry.decided) {
    return entry.contradiction_id && !entry.can_decide
      ? t('disagreement.openForOthers')
      : t('disagreement.open')
  }
  if (entry.resolution === 'supersede' && entry.winner && entry.effective_on) {
    return t('disagreement.applies', {
      number: entry.winner,
      date: formatDate(`${entry.effective_on}T12:00:00`, i18n.language),
    })
  }
  if (entry.resolution === 'both') {
    return entry.sides.some((side) => side.holds_when)
      ? t('disagreement.both')
      : t('disagreement.noConflict')
  }
  return t('disagreement.decided')
}
