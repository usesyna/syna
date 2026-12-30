import {
  CircleCheck,
  CircleSlash,
  CircleX,
  Loader,
  Pencil,
  Play,
  RotateCcw,
  Trash2,
} from 'lucide-react'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useNavigate, useParams } from 'react-router'
import { isApiError } from '@/api/client'
import { errorMessage } from '@/api/errors'
import { isAdminRole, useMe, useProjects } from '@/api/hooks'
import { LoadError } from '@/components/LoadError'
import { Page } from '@/components/Page'
import { Button } from '@/components/ui/Button'
import { EmptyState } from '@/components/ui/EmptyState'
import { iconSm } from '@/components/ui/icon'
import { SegmentedControl } from '@/components/ui/SegmentedControl'
import { Skeleton } from '@/components/ui/Skeleton'
import { pagePaths } from '@/features/pages/paths'
import { useMembers } from '@/features/people/api'
import { SourcesFrame, When, gutter, useNow } from '@/features/sources/parts'
import { TopBarSlot, useCurrentWorkspace, usePageTitle } from '@/features/shell/WorkspaceContext'
import { cn } from '@/lib/cn'
import { formatCost, formatDateTime, formatNumber } from '@/lib/format'
import { useToast } from '@/lib/toast'
import type { Rule, Run } from './api'
import { useDeleteRule, useRule, useRuns, useRunNow, useRuleCommand } from './api'
import { DeleteDialog, RestoreDialog } from './AutomationsPage'
import { AgentLimitsNote, RuleMarkers, SentenceView, StateLabel, StateNote } from './parts'
import { paths } from '@/lib/paths'
import { automationPaths } from './paths'
import { describeRule, ruleName } from './sentence'
import { formatRun } from './schedule'
import { useSentenceContext } from './useSentence'
import { runError } from './runErrors'
import { WaitingNote } from './WaitingNote'

const PAGE = 25
type Outcome = 'all' | 'succeeded' | 'skipped' | 'failed'
const OUTCOME = { succeeded: 'done', skipped: 'skipped', failed: 'failed' } as const

/** /w/:workspace/automations/:ruleId: what a rule does, who it runs as, and what it did. */
export function RulePage() {
  const { t } = useTranslation('automations')
  const { ruleId } = useParams()
  const workspace = useCurrentWorkspace()
  const rule = useRule(ruleId)
  const name = rule.data ? ruleName(rule.data, t) : ''
  usePageTitle({ label: t('title'), href: automationPaths.home(workspace.slug) }, name)

  if (rule.isPending) return <DetailSkeleton />
  if (rule.isError) {
    if (isApiError(rule.error, 404)) {
      return (
        <Page title={t('detail.goneTitle')}>
          <EmptyState
            title={t('detail.goneTitle')}
            description={t('detail.goneBody')}
            actions={
              <Button asChild variant="primary">
                <Link to={automationPaths.home(workspace.slug)}>{t('detail.back')}</Link>
              </Button>
            }
          />
        </Page>
      )
    }
    return <LoadError error={rule.error} onRetry={rule.refetch} />
  }
  return <RuleDetail rule={rule.data} name={name} />
}

function DetailSkeleton() {
  const { t } = useTranslation()
  return (
    <div aria-busy className="mx-auto grid w-full max-w-200 gap-4 px-5 pt-8 sm:px-10 sm:pt-12">
      <span className="sr-only">{t('ui.loading')}</span>
      <Skeleton className="h-8 w-1/2" />
      <Skeleton className="w-5/6" />
      <Skeleton className="w-2/3" />
      <Skeleton className="mt-8 w-full" />
      <Skeleton className="w-full" />
    </div>
  )
}

function RuleDetail({ rule, name }: { rule: Rule; name: string }) {
  const { t, i18n } = useTranslation('automations')
  const { t: common } = useTranslation('common')
  const workspace = useCurrentWorkspace()
  const navigate = useNavigate()
  const notify = useToast()
  const me = useMe().data
  const projects = useProjects(workspace.id).data ?? []
  const members = useMembers(workspace.id, workspace.kind !== 'personal').data ?? []
  const ctx = useSentenceContext(workspace, [rule])
  const run = useRunNow()
  const remove = useDeleteRule()
  const takeOver = useRuleCommand('take-ownership')
  const [restoring, setRestoring] = useState(false)
  const [deleting, setDeleting] = useState(false)
  const now = useNow()
  const segments = describeRule(rule, ctx)
  const isScheduled = rule.trigger.type === 'schedule'
  const ownerMember = members.find((member) => member.user_id === rule.owner_id)
  const needsAdmin =
    rule.action.type === 'database_action' &&
    rule.action.operation === 'create_onboarding_project' &&
    workspace.kind !== 'personal' &&
    (rule.owner_id === null || (ownerMember && !isAdminRole(ownerMember.role)))
  const owner = rule.owner_id === me?.user.id ? t('detail.you') : (ownerMember?.name ?? null)
  const project = projects.find((item) => item.id === rule.project_id)
  const pageId = rule.action.type === 'living_block' ? rule.action.page_id : null
  const channelId = 'conversation_id' in rule.action ? rule.action.conversation_id : null
  const canRun = rule.can_edit && rule.state !== 'disabled' && rule.state !== 'paused'

  return (
    <SourcesFrame
      className="max-w-200"
      eyebrow={
        <>
          <Link to={automationPaths.home(workspace.slug)} className="hover:text-fg hover:underline">
            {t('title')}
          </Link>
          {project ? (
            <>
              <span aria-hidden> / </span>
              {/* Back to the project's own Automations tab. */}
              <Link
                to={paths.projectTab(workspace.slug, project.slug, 'automations')}
                className="hover:text-fg hover:underline"
              >
                {project.name}
              </Link>
            </>
          ) : rule.project_id ? null : (
            // A rule of one project never says every project, even before its project loads.
            <>
              <span aria-hidden> / </span>
              <span>{t('scope.workspace')}</span>
            </>
          )}
        </>
      }
      title={
        <span className="inline-flex flex-wrap items-center gap-x-3 gap-y-1">
          {name}
          <RuleMarkers rule={rule} />
        </span>
      }
    >
      {rule.can_edit ? (
        <TopBarSlot slot="actions">
          {!(
            (rule.action.type === 'database_action' && rule.action.operation === 'steps') ||
            rule.action.type === 'webhook'
          ) && (
            <Button
              size="sm"
              variant="secondary"
              disabled={!canRun}
              loading={run.isPending}
              onClick={() =>
                run.mutate(rule.id, {
                  onSuccess: (queued) =>
                    notify({ title: queued.queued ? t('run.queued') : t('run.alreadyQueued') }),
                  onError: (error) =>
                    notify({
                      tone: 'error',
                      title: t('run.failed'),
                      description: errorMessage(error),
                    }),
                })
              }
            >
              <Play aria-hidden />
              {t('menu.runNow')}
            </Button>
          )}
          <Button asChild size="sm" variant="primary">
            <Link to={automationPaths.edit(workspace.slug, rule.id)}>
              <Pencil aria-hidden />
              {t('menu.edit')}
            </Link>
          </Button>
        </TopBarSlot>
      ) : null}
      <div className={cn(gutter, 'grid gap-8')}>
        <p className="max-w-(--measure) font-display text-xl leading-snug font-medium tracking-heading text-fg-muted text-balance">
          <SentenceView segments={segments} />
        </p>

        <StateNote rule={rule} />
        <WaitingNote rule={rule} />
        <AgentLimitsNote rule={rule} isOwner={rule.owner_id === me?.user.id} />

        <dl className="grid gap-x-8 gap-y-4 text-sm sm:grid-cols-[max-content_1fr]">
          <dt className="font-semibold text-fg-subtle">{t('detail.state')}</dt>
          <dd>
            <StateLabel state={rule.state} className="text-sm" />
          </dd>
          <dt className="font-semibold text-fg-subtle">{t('detail.runsAs')}</dt>
          <dd className="text-fg-muted">
            {owner ? (
              <>
                <span className="font-medium text-fg">{owner}</span>
                {' · '}
                {rule.owner_id === me?.user.id ? t('detail.runsAsYou') : t('detail.runsAsHelp')}
              </>
            ) : (
              t('detail.noOwner')
            )}
            {needsAdmin && (
              <div className="mt-2 flex flex-wrap items-center gap-2">
                {common('errors.adminRuleOwner')}
                {isAdminRole(workspace.role) && (
                  <Button
                    size="xs"
                    variant="secondary"
                    loading={takeOver.isPending}
                    onClick={() =>
                      takeOver.mutate(rule.id, {
                        onError: (error) => notify({ tone: 'error', title: errorMessage(error) }),
                      })
                    }
                  >
                    {t('fix.takeOwnership')}
                  </Button>
                )}
              </div>
            )}
          </dd>
          <dt className="font-semibold text-fg-subtle">{t('detail.scope')}</dt>
          <dd className="text-fg-muted">
            {project ? t('scope.projectNamed', { name: project.name }) : t('scope.workspaceLong')}
          </dd>
          {rule.next_run_at && rule.state === 'active' ? (
            <>
              <dt className="font-semibold text-fg-subtle">{t('detail.nextRun')}</dt>
              <dd className="text-fg-muted tabular-nums">
                <When value={rule.next_run_at} now={now} />
                <span className="text-fg-subtle">
                  {' · '}
                  {isScheduled
                    ? formatRun(new Date(rule.next_run_at), workspace.time_zone, i18n.language)
                    : formatDateTime(rule.next_run_at, i18n.language)}
                </span>
              </dd>
            </>
          ) : null}
          {isScheduled ? (
            <>
              <dt className="font-semibold text-fg-subtle">{t('detail.timeZone')}</dt>
              <dd className="text-fg-muted">
                {t('detail.timeZoneHelp', { zone: workspace.time_zone })}
              </dd>
            </>
          ) : null}
          {pageId && project ? (
            <>
              <dt className="font-semibold text-fg-subtle">{t('detail.page')}</dt>
              <dd>
                <Link
                  to={pagePaths.page(workspace.slug, project.slug, pageId)}
                  className="font-medium text-secondary-text hover:underline"
                >
                  {ctx.pageTitle(pageId) ?? t('detail.openPage')}
                </Link>
              </dd>
            </>
          ) : null}
          {channelId ? (
            <>
              <dt className="font-semibold text-fg-subtle">{t('detail.channel')}</dt>
              <dd>
                {ctx.channelName(channelId) ? (
                  <Link
                    to={paths.conversation(workspace.slug, channelId)}
                    className="font-medium text-secondary-text hover:underline"
                  >
                    #{ctx.channelName(channelId)}
                  </Link>
                ) : (
                  <span className="text-fg-muted">{t('pickers.channelUnavailable')}</span>
                )}
              </dd>
            </>
          ) : null}
        </dl>

        {rule.can_edit && (rule.is_default ? rule.edited : true) ? (
          <div className="flex flex-wrap gap-2">
            {rule.is_default && rule.edited ? (
              <Button size="sm" variant="ghost" onClick={() => setRestoring(true)}>
                <RotateCcw aria-hidden />
                {t('restore.action')}
              </Button>
            ) : null}
            {!rule.is_default ? (
              <Button size="sm" variant="ghost" onClick={() => setDeleting(true)}>
                <Trash2 aria-hidden />
                {t('menu.delete')}
              </Button>
            ) : null}
          </div>
        ) : null}

        <RunHistory rule={rule} />
      </div>
      <RestoreDialog rule={rule} name={name} open={restoring} onOpenChange={setRestoring} />
      <DeleteDialog
        rule={rule}
        name={name}
        open={deleting}
        onOpenChange={setDeleting}
        pending={remove.isPending}
        error={remove.error}
        onConfirm={() =>
          remove.mutate(rule.id, {
            onSuccess: () => {
              notify({ title: t('delete.done', { name }) })
              void navigate(automationPaths.home(workspace.slug))
            },
          })
        }
      />
    </SourcesFrame>
  )
}

export function RunHistory({ rule }: { rule: Rule }) {
  const { t } = useTranslation('automations')
  const [outcome, setOutcome] = useState<Outcome>('all')
  // The server filters by how a run ended, so every page of the history is of that kind.
  const runs = useRuns(rule.id, PAGE, rule.can_edit, outcome === 'all' ? null : OUTCOME[outcome])
  const now = useNow()
  if (!rule.can_edit) {
    return (
      <section aria-labelledby="rule-runs">
        <HistoryHead />
        <p className="text-sm text-fg-subtle">{t('history.editorsOnly')}</p>
      </section>
    )
  }
  const shown = runs.data?.pages.flatMap((page) => page.items) ?? []
  return (
    <section aria-labelledby="rule-runs" className="grid gap-3">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <HistoryHead />
        <SegmentedControl<Outcome>
          label={t('history.filter')}
          value={outcome}
          onValueChange={setOutcome}
          options={(['all', 'succeeded', 'skipped', 'failed'] as const).map((value) => ({
            value,
            label: t(`history.outcomes.${value}`),
          }))}
        />
      </div>
      {runs.isPending ? (
        <div aria-busy className="grid gap-3 border-t border-border pt-4">
          <Skeleton className="w-2/3" />
          <Skeleton className="w-1/2" />
        </div>
      ) : runs.isError ? (
        <LoadError error={runs.error} onRetry={runs.refetch} className="p-0 sm:p-0" />
      ) : shown.length === 0 ? (
        <p className="border-t border-border pt-4 text-sm text-fg-subtle">
          {outcome === 'all' ? t('history.none') : t('history.noneMatching')}
        </p>
      ) : (
        <ol aria-label={t('history.title')} className="border-t border-border">
          {shown.map((run) => (
            <RunRow
              key={run.id}
              run={run}
              now={now}
              delivers={
                rule.action.type === 'connection_action' ||
                rule.action.type === 'webhook' ||
                (rule.action.type === 'database_action' &&
                  rule.action.steps.some(
                    (step) => step.type === 'connection_action' || step.type === 'webhook',
                  ))
              }
            />
          ))}
        </ol>
      )}
      {runs.hasNextPage ? (
        <Button
          variant="ghost"
          size="sm"
          className="justify-self-start"
          onClick={() => void runs.fetchNextPage()}
          loading={runs.isFetchingNextPage}
        >
          {t('history.more')}
        </Button>
      ) : null}
    </section>
  )
}

function HistoryHead() {
  const { t } = useTranslation('automations')
  return (
    <h2 id="rule-runs" className="font-display text-lg font-semibold tracking-heading">
      {t('history.title')}
    </h2>
  )
}

const STATUS_ICON = {
  running: Loader,
  succeeded: CircleCheck,
  skipped: CircleSlash,
  failed: CircleX,
} as const

function RunRow({ run, now, delivers }: { run: Run; now: number; delivers: boolean }) {
  const { t, i18n } = useTranslation('automations')
  const Icon = STATUS_ICON[run.status]
  // A run that produced what was already there wrote nothing: shown, but without the weight of an outcome.
  const quiet = run.unchanged
  const skipped = Object.entries(run.skipped).filter(
    ([reason, count]) => count > 0 && !(quiet && reason === 'unchanged'),
  )
  const cost = run.cost_usd === null ? null : Number(run.cost_usd)
  return (
    <li
      className={cn(
        'grid grid-cols-[auto_1fr] gap-x-3 gap-y-1 border-b border-border py-3 text-sm',
        quiet && 'text-fg-subtle',
      )}
    >
      <Icon
        aria-hidden
        className={cn(
          iconSm,
          'mt-0.5',
          run.status === 'failed'
            ? 'text-danger-text'
            : run.status === 'succeeded'
              ? 'text-success'
              : 'text-fg-subtle',
          run.status === 'running' && 'motion-safe:animate-spin',
        )}
      />
      <div className="grid min-w-0 gap-1">
        <p className="flex flex-wrap items-baseline gap-x-2">
          <span className={quiet ? 'font-medium' : 'font-semibold'}>
            {quiet ? t('history.unchanged') : t(`history.status.${run.status}`)}
          </span>
          <span className="text-fg-muted">
            {t(`history.trigger.${run.trigger}` as 'history.trigger.manual', {
              defaultValue: run.trigger,
            })}
          </span>
          <span className="text-xs text-fg-subtle tabular-nums">
            <When value={run.created_at} now={now} />
          </span>
        </p>
        <p className={cn('tabular-nums', quiet ? 'text-fg-subtle' : 'text-fg-muted')}>
          {t('history.counts', {
            read: formatNumber(run.read_count, i18n.language),
            written: formatNumber(run.written_count, i18n.language),
          })}
          {run.model_calls > 0 ? (
            <>
              {' · '}
              {t('history.modelCalls', { count: run.model_calls })}
              {cost !== null ? ` · ${formatCost(cost, i18n.language)}` : ''}
            </>
          ) : null}
        </p>
        {run.model_calls > 0 && (
          <details className="text-xs text-fg-subtle">
            <summary className="w-fit cursor-pointer rounded-xs font-medium focus-visible:outline-focus">
              {t('history.modelUsage')}
            </summary>
            <p className="mt-1">
              {t('history.tokenUsage', {
                input: formatNumber(run.input_tokens, i18n.language),
                output: formatNumber(run.output_tokens, i18n.language),
              })}
            </p>
          </details>
        )}
        {skipped.length ? (
          <ul className="grid gap-0.5 text-xs text-fg-subtle">
            {skipped.map(([reason, count]) => (
              <li key={reason}>
                {t(
                  // A connection action that already did its work says "delivered", not "known".
                  `skipped.${delivers && reason === 'duplicate' ? 'duplicateDelivered' : reason}` as 'skipped.other',
                  { count, defaultValue: t('skipped.other', { count, reason }) },
                )}
              </li>
            ))}
          </ul>
        ) : null}
        {run.error ? (
          <p className="rounded-sm bg-danger-soft px-2 py-1.5 text-xs text-danger-text">
            {runError(run.error, t)}
          </p>
        ) : null}
      </div>
    </li>
  )
}
