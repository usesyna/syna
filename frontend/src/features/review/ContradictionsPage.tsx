import { useQueryClient } from '@tanstack/react-query'
import {
  ArrowLeftRight,
  CalendarClock,
  Check,
  Clock,
  FolderClosed,
  GitCompareArrows,
  Layers,
  ShieldOff,
  Undo2,
  Unlink2,
} from 'lucide-react'
import { useMemo, useState } from 'react'
import type { FormEvent, ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useSearchParams } from 'react-router'
import { ApiError } from '@/api/client'
import { errorMessage } from '@/api/errors'
import { useProjects, useWorkspaces } from '@/api/hooks'
import { LoadError } from '@/components/LoadError'
import { Button } from '@/components/ui/Button'
import { Callout } from '@/components/ui/Callout'
import { EmptyState } from '@/components/ui/EmptyState'
import { iconSm } from '@/components/ui/icon'
import { Input, Textarea } from '@/components/ui/Input'
import { Kbd } from '@/components/ui/Kbd'
import { memoryKeys, usePeopleNames, useWritableProjects } from '@/features/memories/api'
import { useShortcuts } from '@/features/memories/keys'
import { Markdown } from '@/features/memories/Markdown'
import { ItemLevel } from '@/features/memories/marks'
import { canEditIn } from '@/features/pages/roles'
import { useProjectScope, useScopedTitle } from '@/features/projects/scope'
import { useCurrentWorkspace, useIsPersonal } from '@/features/shell/WorkspaceContext'
import { cn } from '@/lib/cn'
import { formatDate } from '@/lib/format'
import { paths } from '@/lib/paths'
import { useToast } from '@/lib/toast'
import { keywords } from './highlight'
import {
  contradictionKeys,
  isNoConflict,
  reopenContradiction,
  resolveContradiction,
  statement,
  useContradiction,
  useContradictions,
  wording,
} from './contradictions'
import type { Contradiction, ContradictionDecision, Resolution } from './contradictions'
import { Evidence, ReviewSkeleton } from './ReviewPage'
import { ReviewNav } from './ReviewNav'

/** "They do not contradict each other" is saved as both, with nothing to tell apart. */
type Choice = Resolution | 'none'

const choices: { key: Choice; icon: typeof Check }[] = [
  { key: 'keep', icon: Check },
  { key: 'supersede', icon: CalendarClock },
  { key: 'both', icon: ArrowLeftRight },
  { key: 'none', icon: Unlink2 },
  { key: 'merge', icon: Layers },
]

function offers(pair: Contradiction, choice: Choice): boolean {
  // The same thing said twice does not contradict itself.
  if (choice === 'none') return pair.relation !== 'duplicate'
  return pair.resolutions.includes(choice)
}

/**
 * The review queue of facts and other sources that disagree, one pair at a time, and the decisions taken.
 * Under review by default; knowledge health shows it with its own navigation and title.
 */
export function ContradictionsPage({ nav, section }: { nav?: ReactNode; section?: string } = {}) {
  const { t } = useTranslation('review')
  const workspace = useCurrentWorkspace()
  const scope = useProjectScope()
  const writable = useWritableProjects(workspace)
  const projectsLoaded = useProjects(workspace.id).isSuccess
  const reviews = scope ? canEditIn(scope) : writable.length > 0
  const [params, setParams] = useSearchParams()
  const history = params.get('view') === 'decisions'
  const queue = useContradictions(workspace.id, scope?.id, history ? 'resolved' : 'open')
  useScopedTitle(section ?? t('title'), t('contradictions.title'))

  const all = useMemo(() => queue.data?.pages.flatMap((page) => page.items) ?? [], [queue.data])
  // A pair named in the link is read on its own when the loaded queue does not hold it:
  // never another pair in its place.
  const caseId = params.get('case')
  const listed = caseId ? all.find((item) => item.id === caseId) : undefined
  const explicitId = caseId && queue.isSuccess && !listed ? caseId : undefined
  const explicit = useContradiction(explicitId)
  // A pair read on its own may be of another workspace or project than the one shown:
  // it is never shown, nor decided, under this heading.
  const elsewhere =
    explicit.data &&
    (explicit.data.workspace_id !== workspace.id ||
      (scope !== null && !explicit.data.facts.some((fact) => fact.item.project_id === scope.id)))
      ? explicit.data
      : undefined
  const current = caseId ? (listed ?? (elsewhere ? undefined : explicit.data)) : all[0]
  const unavailable = explicitId !== undefined && explicit.isError ? explicit.error : null
  const position = current ? all.indexOf(current) : -1
  // Why the last decision on a pair was refused (a 409). It stays until the reviewer
  // moves on, whatever the queue holds once read again: never another pair in its place.
  const [refused, setRefused] = useState<{ id: string; message: string } | null>(null)

  function pick(id: string | null, view = history) {
    setRefused(null)
    const next = new URLSearchParams()
    if (view) next.set('view', 'decisions')
    if (id) next.set('case', id)
    setParams(next, { replace: true })
  }

  useShortcuts(
    {
      j: () => all[position + 1] && pick(all[position + 1]!.id),
      k: () => all[position - 1] && pick(all[position - 1]!.id),
    },
    Boolean(current),
  )

  const others = all.filter((item) => item !== current)

  return (
    <div className="w-full max-w-280 px-4 pt-6 pb-24 sm:px-8">
      <header className="flex flex-wrap items-center gap-x-6 gap-y-3">
        {nav ?? <ReviewNav />}
        <div className="ml-auto flex items-center gap-2">
          {!history && current ? (
            <span className="text-sm font-semibold text-fg tabular-nums" aria-live="polite">
              {queue.hasNextPage
                ? t('leftMore', { count: all.length })
                : t('left', { count: all.length })}
            </span>
          ) : null}
          <Button size="sm" variant="ghost" onClick={() => pick(null, !history)}>
            <Clock aria-hidden />
            {history ? t('contradictions.showOpen') : t('contradictions.showDecisions')}
          </Button>
        </div>
      </header>
      <p className="mt-4 max-w-(--measure) text-sm text-fg-muted">
        {history ? t('contradictions.historyLead') : t('contradictions.lead')}
      </p>

      <div className="mt-6">
        {refused ? (
          <div role="alert" className="mb-6 grid justify-items-start gap-3">
            <Callout tone="warning" className="w-full">
              {refused.message}
            </Callout>
            <Button size="sm" onClick={() => pick(null)}>
              {t('contradictions.unavailable.back')}
            </Button>
          </div>
        ) : null}
        {refused && current?.id !== refused.id ? null : queue.isPending ||
          (explicitId !== undefined && explicit.isPending) ? (
          <ReviewSkeleton />
        ) : queue.isError ? (
          <LoadError error={queue.error} onRetry={() => void queue.refetch()} />
        ) : unavailable ? (
          unavailable instanceof ApiError && unavailable.status === 404 ? (
            <EmptyState
              titleAs="h3"
              title={t('contradictions.unavailable.title')}
              description={t('contradictions.unavailable.body')}
              actions={
                <Button size="sm" onClick={() => pick(null)}>
                  {t('contradictions.unavailable.back')}
                </Button>
              }
              className="py-10"
            />
          ) : (
            <LoadError error={unavailable} onRetry={() => void explicit.refetch()} />
          )
        ) : elsewhere ? (
          <Elsewhere pair={elsewhere} onBack={() => pick(null)} />
        ) : current ? (
          <>
            <CaseView
              key={current.id}
              pair={current}
              onResolved={() => pick(others[position]?.id ?? others[0]?.id ?? null)}
              onRefused={(message) => {
                // The pair is named in the link, so a queue read again shows no other.
                pick(current.id)
                setRefused({ id: current.id, message })
              }}
              onStart={() => setRefused(null)}
              onReopened={() => pick(current.id, false)}
            />
            {others.length ? (
              <section aria-labelledby="pair-list" className="mt-10">
                <h3 id="pair-list" className="mb-1 text-xs font-semibold text-fg-subtle">
                  {history ? t('contradictions.earlier') : t('upNext')}
                </h3>
                <ul className="border-t border-border">
                  {others.map((pair) => (
                    <li key={pair.id} className="border-b border-border">
                      <PairRow pair={pair} onPick={() => pick(pair.id)} />
                    </li>
                  ))}
                </ul>
              </section>
            ) : null}
            {queue.hasNextPage ? (
              <div className="py-6 text-center">
                <Button
                  loading={queue.isFetchingNextPage}
                  onClick={() => void queue.fetchNextPage()}
                >
                  {t('loadMore')}
                </Button>
              </div>
            ) : null}
          </>
        ) : projectsLoaded && !reviews ? (
          <EmptyState
            icon={ShieldOff}
            titleAs="h3"
            title={t('noAccess.title')}
            description={scope ? t('noAccess.bodyProject') : t('noAccess.body')}
            className="py-6"
          />
        ) : (
          <EmptyState
            titleAs="h3"
            title={history ? t('contradictions.noDecisions') : t('caughtUp.title')}
            description={t('contradictions.emptyBody')}
            className="py-10"
          />
        )}
      </div>
    </div>
  )
}

/** A pair a link names that is of another workspace or project than the one shown. */
function Elsewhere({ pair, onBack }: { pair: Contradiction; onBack: () => void }) {
  const { t } = useTranslation('review')
  const slug = useWorkspaces().find((item) => item.id === pair.workspace_id)?.slug
  const view = pair.status === 'resolved' ? 'view=decisions&' : ''
  return (
    <EmptyState
      titleAs="h3"
      title={t('contradictions.elsewhere.title')}
      description={t('contradictions.elsewhere.body')}
      actions={
        <>
          {slug ? (
            <Button asChild size="sm">
              <Link to={`${paths.review(slug)}/contradictions?${view}case=${pair.id}`}>
                {t('contradictions.elsewhere.open')}
              </Link>
            </Button>
          ) : null}
          <Button size="sm" variant="ghost" onClick={onBack}>
            {t('contradictions.unavailable.back')}
          </Button>
        </>
      }
      className="py-10"
    />
  )
}

function PairRow({ pair, onPick }: { pair: Contradiction; onPick: () => void }) {
  const { t, i18n } = useTranslation('review')
  const workspace = useCurrentWorkspace()
  const project = useProjects(workspace.id).data?.find((item) => item.id === pair.project_id)
  const day = pair.decided_at ?? pair.created_at
  return (
    <button
      type="button"
      onClick={onPick}
      className="flex min-h-9 w-full cursor-pointer items-center gap-2.5 px-1 py-1.5 text-left text-sm text-fg-muted transition-colors duration-(--duration-fast) hover:bg-subtle hover:text-fg"
    >
      {pair.status === 'resolved' ? (
        <Check aria-hidden className={cn(iconSm, 'text-secondary-text')} />
      ) : (
        <GitCompareArrows aria-hidden className={cn(iconSm, 'text-warning-text')} />
      )}
      <span className="min-w-0 flex-1 truncate">{statement(pair.facts[0]!)}</span>
      <span className="shrink-0 text-xs text-fg-subtle">
        {[project?.name, formatDate(day, i18n.language)].filter(Boolean).join(' · ')}
        {pair.resolution
          ? ` · ${t(`contradictions.resolution.${isNoConflict(pair) ? 'none' : pair.resolution}`)}`
          : ''}
        {pair.resolution && !pair.current ? ` · ${t('contradictions.editedSince')}` : ''}
      </span>
    </button>
  )
}

function CaseView({
  pair,
  onResolved,
  onRefused,
  onStart,
  onReopened,
}: {
  pair: Contradiction
  onResolved: () => void
  /** A decision was refused (a 409): the page says why, whatever it shows next. */
  onRefused: (message: string) => void
  onStart?: () => void
  onReopened: () => void
}) {
  const { t, i18n } = useTranslation('review')
  const workspace = useCurrentWorkspace()
  const isPersonal = useIsPersonal()
  const names = usePeopleNames(workspace)
  const project = useProjects(workspace.id).data?.find((item) => item.id === pair.project_id)
  const [action, setAction] = useState<Choice | null>(null)
  const open = pair.status === 'open'
  const context = wording(pair)
  // A decision is bound to the facts as shown: when they change, an open form starts over.
  const revisions = pair.facts.map((fact) => fact.revision)
  const decidedBy = pair.decided_by_id ? names.get(pair.decided_by_id) : undefined

  return (
    <section aria-labelledby="case-title" className="grid gap-5">
      <header>
        <p className="flex flex-wrap items-center gap-1.5 text-xs text-fg-subtle">
          <FolderClosed aria-hidden className={iconSm} />
          {project?.name}
          {isPersonal ? null : <ItemLevel rank={pair.level_rank} />}
        </p>
        <h2
          id="case-title"
          tabIndex={-1}
          className="mt-2 font-display text-2xl leading-snug font-semibold tracking-heading text-balance"
        >
          {t(`contradictions.relation.${pair.relation}`, { context })}
        </h2>
        <p className="mt-1 max-w-(--measure) text-sm text-fg-muted">
          {open
            ? pair.reopened
              ? t('contradictions.reopened')
              : pair.reason || t(`contradictions.reason.${pair.relation}`, { context })
            : pair.current
              ? t('contradictions.recorded', { context })
              : t('contradictions.recordedEarlier')}
        </p>
      </header>

      {pair.resolution ? (
        <div className="grid justify-items-start gap-2">
          <Callout
            tone={open ? 'note' : 'decision'}
            icon={<Check aria-hidden />}
            label={open ? t('contradictions.decidedBefore') : t('contradictions.decided')}
            className="w-full"
          >
            <Outcome pair={pair} />
          </Callout>
          {!open && pair.current && pair.can_resolve ? (
            <Undo pair={pair} onDone={onReopened} onRefused={onRefused} />
          ) : null}
        </div>
      ) : null}

      {/* One block, the two facts side by side, as the mockup compares them. */}
      <div className="grid divide-y divide-border overflow-hidden rounded-lg border border-border-strong bg-surface shadow-control lg:grid-cols-2 lg:divide-x lg:divide-y-0">
        {pair.facts.map((fact, index) => (
          <FactColumn key={fact.item.id} pair={pair} index={index} />
        ))}
      </div>

      {open && pair.can_resolve ? (
        action ? (
          <DecisionForm
            key={revisions.join('|')}
            pair={pair}
            revisions={revisions}
            action={action}
            onCancel={() => setAction(null)}
            onDone={onResolved}
            onRefused={(message) => {
              setAction(null)
              onRefused(message)
            }}
          />
        ) : (
          <div
            className="flex flex-wrap gap-2"
            role="group"
            aria-label={t('contradictions.resolveLabel')}
          >
            {choices
              .filter(({ key }) => offers(pair, key))
              .map(({ key, icon: Icon }) => (
                <Button
                  key={key}
                  size="sm"
                  onClick={() => {
                    onStart?.()
                    setAction(key)
                  }}
                >
                  <Icon aria-hidden />
                  {t(`contradictions.choose.${key}`, { context })}
                </Button>
              ))}
          </div>
        )
      ) : open ? (
        <p className="text-sm text-fg-subtle">{t('contradictions.editorsDecide', { context })}</p>
      ) : null}

      <footer className="flex flex-wrap items-center gap-2 border-t border-border pt-3 text-xs text-fg-subtle">
        <Clock aria-hidden className={iconSm} />
        {pair.decided_at && !open
          ? t('contradictions.decidedBy', {
              name: decidedBy ?? t('contradictions.someone'),
              date: formatDate(pair.decided_at, i18n.language),
            })
          : t('contradictions.detected', {
              date: formatDate(pair.created_at, i18n.language),
              context,
            })}
      </footer>
    </section>
  )
}

/** Takes a decision back: the pair is open again. Refused as a decision is. */
function Undo({
  pair,
  onDone,
  onRefused,
}: {
  pair: Contradiction
  onDone: () => void
  onRefused: (message: string) => void
}) {
  const { t } = useTranslation('review')
  const queryClient = useQueryClient()
  const notify = useToast()
  const [pending, setPending] = useState(false)

  async function undo() {
    setPending(true)
    try {
      await reopenContradiction(pair.id)
      notify({ title: t('contradictions.undone') })
      onDone()
    } catch (caught) {
      onRefused(errorMessage(caught))
    } finally {
      setPending(false)
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: contradictionKeys.all }),
        queryClient.invalidateQueries({ queryKey: memoryKeys.all }),
      ])
    }
  }

  return (
    <Button size="sm" loading={pending} onClick={() => void undo()}>
      <Undo2 aria-hidden />
      {t('contradictions.undo')}
    </Button>
  )
}

function FactColumn({ pair, index }: { pair: Contradiction; index: number }) {
  const { t, i18n } = useTranslation('review')
  const workspace = useCurrentWorkspace()
  const isPersonal = useIsPersonal()
  const names = usePeopleNames(workspace)
  const fact = pair.facts[index]!
  const item = fact.item
  const words = useMemo(() => keywords(`${item.title ?? ''} ${fact.body}`), [item.title, fact.body])
  const title = statement(fact)
  const context = wording(pair)
  const isFact = item.kind === 'fact'
  // What a source says about it, word for word; its beginning when that is not known.
  const said = isFact ? (title !== fact.body.trim() ? fact.body : '') : fact.body
  const day = isFact ? item.created_at : fact.dated_at
  const author = (item.author?.user_id && names.get(item.author.user_id)) || item.author?.name
  const state =
    pair.winner_id === item.id
      ? 'chosen'
      : item.review_status === 'rejected'
        ? 'set_aside'
        : pair.resolution === 'supersede'
          ? 'replaced'
          : null
  return (
    <section
      aria-label={t('contradictions.fact', { number: index + 1, context })}
      className="flex min-w-0 flex-col"
    >
      <div className="px-5 pt-4 pb-5">
        <p className="flex flex-wrap items-center gap-1.5 text-xs text-fg-subtle">
          <span className="font-semibold text-fg-muted">
            {t('contradictions.fact', { number: index + 1, context })}
          </span>
          {isPersonal ? null : <ItemLevel rank={item.level_rank} />}
          {state ? (
            <span className="font-semibold text-secondary-text">
              · {t(`contradictions.state.${state}`)}
            </span>
          ) : null}
        </p>
        <h3 className="mt-2 font-display text-lg leading-snug font-semibold text-balance wrap-anywhere">
          {title}
        </h3>
        {fact.passage ? (
          <blockquote className="mt-2 border-l-2 border-border-strong pl-2.5 text-sm wrap-anywhere">
            {fact.passage}
          </blockquote>
        ) : said ? (
          <div className="mt-2 text-sm">
            <Markdown>{said}</Markdown>
          </div>
        ) : null}
        <p className="mt-2 text-xs text-fg-subtle">
          {[author, day ? formatDate(day, i18n.language) : t('contradictions.noDate')]
            .filter(Boolean)
            .join(' · ')}
        </p>
      </div>
      <div className="grid flex-1 content-start gap-2 border-t border-border bg-subtle px-5 py-4">
        {isFact ? <h4 className="text-xs font-semibold text-fg-subtle">{t('evidence')}</h4> : null}
        {!isFact ? null : fact.evidence.length ? (
          <ul className="grid gap-2">
            {fact.evidence.map((evidence, position) => (
              <li key={evidence.id ?? `${evidence.state}-${position}`}>
                <Evidence evidence={evidence} words={words} />
              </li>
            ))}
          </ul>
        ) : (
          <p className="text-sm text-fg-subtle">{t('noEvidence')}</p>
        )}
        <Link
          to={
            fact.page_id
              ? `/pages/${fact.page_id}`
              : fact.whiteboard_id
                ? `/whiteboards/${fact.whiteboard_id}`
                : paths.memory(workspace.slug, item.id)
          }
          className="text-xs font-semibold text-secondary-text hover:underline"
        >
          {t('contradictions.openFact', { context: isFact ? undefined : 'source' })}
        </Link>
      </div>
    </section>
  )
}

function Outcome({ pair }: { pair: Contradiction }) {
  const { t, i18n } = useTranslation('review')
  const context = wording(pair)
  const index = pair.facts.findIndex((fact) => fact.item.id === pair.winner_id)
  const winner = index >= 0 ? t('contradictions.fact', { number: index + 1, context }) : ''
  switch (pair.resolution) {
    case 'keep':
      return t('contradictions.outcome.keep', { fact: winner })
    case 'supersede':
      return t('contradictions.outcome.supersede', {
        fact: winner,
        date: pair.effective_on ? formatDate(`${pair.effective_on}T12:00:00`, i18n.language) : '',
        context,
      })
    case 'both':
      return isNoConflict(pair)
        ? t('contradictions.outcome.none')
        : t('contradictions.outcome.bothWith', {
            first: pair.first_context ?? '…',
            second: pair.second_context ?? '…',
            context,
          })
    case 'merge':
      return t('contradictions.outcome.merge')
    default:
      return null
  }
}

function DecisionForm({
  pair,
  revisions,
  action,
  onCancel,
  onDone,
  onRefused,
}: {
  pair: Contradiction
  /** The revision of each of the two as shown. */
  revisions: string[]
  action: Choice
  onCancel: () => void
  onDone: () => void
  /** The pair changed or was decided meanwhile: it was read again, the form closes. */
  onRefused: (message: string) => void
}) {
  const { t } = useTranslation('review')
  const queryClient = useQueryClient()
  const notify = useToast()
  const context = wording(pair)
  // The latest of the two sources, when both dates are known; else the one added last.
  const [first, second] = pair.facts
  const firstIsLater =
    context && first!.dated_at && second!.dated_at && first!.dated_at > second!.dated_at
  const [winner, setWinner] = useState((firstIsLater ? first! : second!).item.id)
  const [date, setDate] = useState('')
  const [contexts, setContexts] = useState(['', ''])
  const [merged, setMerged] = useState('')
  const [pending, setPending] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const ready =
    action === 'supersede'
      ? Boolean(date)
      : action === 'merge'
        ? Boolean(merged.trim())
        : action === 'both'
          ? contexts.every((value) => value.trim())
          : true

  async function submit(event?: FormEvent) {
    event?.preventDefault()
    if (!ready || pending) return
    const decision: ContradictionDecision = {
      resolution: action === 'none' ? 'both' : action,
      revisions,
      ...(action === 'none' ? { no_conflict: true } : {}),
    }
    if (action === 'keep' || action === 'supersede') decision.winner_id = winner
    if (action === 'supersede') decision.effective_on = date
    if (action === 'both') {
      decision.first_context = contexts[0]!.trim()
      decision.second_context = contexts[1]!.trim()
    }
    if (action === 'merge') decision.merged_text = merged.trim()
    setPending(true)
    setError(null)
    try {
      await resolveContradiction(pair.id, decision)
      notify({ title: t('contradictions.saved') })
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: contradictionKeys.all }),
        queryClient.invalidateQueries({ queryKey: memoryKeys.all }),
      ])
      onDone()
    } catch (caught) {
      if (caught instanceof ApiError && caught.status === 409) {
        // Said first: the pair read again may be gone, and this form with it.
        onRefused(
          caught.code === 'contradiction.changed'
            ? t('contradictions.changed', { context })
            : errorMessage(caught),
        )
        await queryClient.invalidateQueries({ queryKey: contradictionKeys.all })
        return
      }
      setError(errorMessage(caught))
    } finally {
      setPending(false)
    }
  }

  const winnerField = (
    <fieldset className="grid gap-1.5">
      <legend className="mb-1 text-xs font-semibold text-fg-muted">
        {t('contradictions.form.winner', { context })}
      </legend>
      {pair.facts.map((fact, index) => (
        <label
          key={fact.item.id}
          className={cn(
            'flex cursor-pointer items-center gap-2 rounded-sm border border-border px-3 py-2 text-sm has-[:focus-visible]:shadow-focus',
            winner === fact.item.id && 'border-secondary bg-secondary-soft',
          )}
        >
          <input
            type="radio"
            name="winner"
            value={fact.item.id}
            checked={winner === fact.item.id}
            onChange={() => setWinner(fact.item.id)}
            className="accent-(--color-secondary)"
          />
          <span className="shrink-0 font-semibold">
            {t('contradictions.fact', { number: index + 1, context })}
          </span>
          <span className="min-w-0 truncate text-fg-muted">{statement(fact)}</span>
        </label>
      ))}
    </fieldset>
  )

  return (
    <form
      onSubmit={submit}
      onKeyDown={(event) => {
        if (event.key === 'Escape') {
          event.preventDefault()
          onCancel()
        }
        if (event.key === 'Enter' && (event.metaKey || event.ctrlKey)) {
          event.preventDefault()
          void submit()
        }
      }}
      className="grid gap-4 rounded-lg border border-border-strong bg-surface px-5 py-4 shadow-control"
    >
      <div>
        <h3 className="font-display text-lg font-semibold">
          {t(`contradictions.choose.${action}`, { context })}
        </h3>
        <p className="mt-1 max-w-(--measure) text-sm text-fg-muted">
          {t(`contradictions.help.${action}`, { context })}
        </p>
      </div>
      {action === 'keep' ? winnerField : null}
      {action === 'supersede' ? (
        <div className="grid gap-4 sm:grid-cols-[minmax(0,1fr)_12rem]">
          {winnerField}
          <label className="grid content-start gap-1.5 text-xs font-semibold text-fg-muted">
            {t('contradictions.form.date')}
            <Input type="date" required value={date} onChange={(e) => setDate(e.target.value)} />
          </label>
        </div>
      ) : null}
      {action === 'both' ? (
        <div className="grid gap-4 sm:grid-cols-2">
          {pair.facts.map((fact, index) => (
            <label
              key={fact.item.id}
              className="grid content-start gap-1.5 text-xs font-semibold text-fg-muted"
            >
              {t('contradictions.form.context', { number: index + 1, context })}
              <Textarea
                rows={2}
                required
                autoFocus={index === 0}
                maxLength={800}
                value={contexts[index]}
                onChange={(event) =>
                  setContexts((values) =>
                    values.map((value, at) => (at === index ? event.target.value : value)),
                  )
                }
              />
            </label>
          ))}
        </div>
      ) : null}
      {action === 'merge' ? (
        <label className="grid gap-1.5 text-xs font-semibold text-fg-muted">
          {t('contradictions.form.merged')}
          <Textarea
            rows={3}
            required
            autoFocus
            value={merged}
            onChange={(event) => setMerged(event.target.value)}
          />
        </label>
      ) : null}
      <p className="text-xs text-fg-subtle">{t('contradictions.audience')}</p>
      {error ? (
        <p role="alert" className="text-sm text-danger-text">
          {error}
        </p>
      ) : null}
      <div className="flex flex-wrap items-center gap-2">
        <Button type="submit" size="sm" variant="primary" disabled={!ready} loading={pending}>
          <Check aria-hidden />
          {t('contradictions.save')}
          <Kbd tone="inverse" className="ml-0.5 hidden sm:inline-flex">
            ⌘↵
          </Kbd>
        </Button>
        <Button size="sm" variant="ghost" onClick={onCancel}>
          {t('cancelEdit')}
          <Kbd className="ml-0.5 hidden sm:inline-flex">esc</Kbd>
        </Button>
      </div>
    </form>
  )
}
