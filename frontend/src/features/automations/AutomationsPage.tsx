import { useQueryClient } from '@tanstack/react-query'
import { Ellipsis, FileText, Pencil, Play, Plus, RotateCcw, Trash2, Workflow } from 'lucide-react'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useNavigate } from 'react-router'
import { errorMessage } from '@/api/errors'
import { isAdminRole, useProjects } from '@/api/hooks'
import type { Project } from '@/api/hooks'
import { ConfirmDialog } from '@/components/ConfirmDialog'
import { LoadError } from '@/components/LoadError'
import { Button, IconButton } from '@/components/ui/Button'
import { Switch } from '@/components/ui/Checkbox'
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from '@/components/ui/DropdownMenu'
import { EmptyState } from '@/components/ui/EmptyState'
import { Skeleton } from '@/components/ui/Skeleton'
import { Tooltip } from '@/components/ui/Tooltip'
import { useShortcuts } from '@/features/memories/keys'
import { pagePaths } from '@/features/pages/paths'
import { When, gutter, useNow } from '@/features/sources/parts'
import { canEditIn } from '@/features/pages/roles'
import { useProjectScope, useScopedTitle } from '@/features/projects/scope'
import { TopBarSlot, useCurrentWorkspace } from '@/features/shell/WorkspaceContext'
import { cn } from '@/lib/cn'
import { formatCost, formatNumber } from '@/lib/format'
import { paths } from '@/lib/paths'
import { useToast } from '@/lib/toast'
import type { Overview, OverviewRule, Rule } from './api'
import {
  automationKeys,
  useDeleteRule,
  useOverview,
  useRuleCommand,
  useRules,
  useRunNow,
  useUpdateRule,
} from './api'
import { RuleMarkers, SentenceView, StateLabel, StateNote, ruleScopes } from './parts'
import { automationPaths } from './paths'
import { describeRule, ruleName } from './sentence'
import type { SentenceContext } from './sentence'
import { useSentenceContext } from './useSentence'
import { WebhooksSection } from './WebhooksSection'

/** /w/:workspace/automations: every rule the reader can see, grouped, with its state. */
export function AutomationsPage() {
  const { t } = useTranslation('automations')
  const workspace = useCurrentWorkspace()
  const navigate = useNavigate()
  const scope = useProjectScope()
  const rules = useRules(workspace.id, scope?.id)
  const projects = useProjects(workspace.id).data ?? []
  const admin = isAdminRole(workspace.role)
  const overview = useOverview(workspace.id, true, scope?.id)
  // In a project, its editors write its rules; a new rule starts scoped to it.
  const canCreate = scope ? canEditIn(scope) : ruleScopes(workspace, projects).length > 0
  const createPath = automationPaths.create(workspace.slug, scope?.id)
  const ctx = useSentenceContext(workspace, rules.data ?? [])
  useScopedTitle(t('title'))
  useShortcuts({ c: () => void navigate(createPath) }, canCreate)

  const list = rules.data ?? []
  const stats = new Map((overview.data?.rules ?? []).map((rule) => [rule.id, rule]))
  const defaults = list.filter((rule) => rule.is_default)
  const blocks = list.filter((rule) => !rule.is_default && rule.action.type === 'living_block')
  const custom = list.filter((rule) => !rule.is_default && rule.action.type !== 'living_block')

  return (
    <div className="pb-16">
      <header className={cn(gutter, 'pt-6')}>
        <h2 className="sr-only">{t('title')}</h2>
        <p className="max-w-[62ch] text-sm text-fg-muted">
          {scope ? t('leadProject', { name: scope.name }) : t('lead')}
        </p>
      </header>
      {canCreate ? (
        <TopBarSlot slot="actions">
          <Tooltip content={t('home.create')} shortcut="c">
            <Button asChild variant="primary" size="sm">
              <Link to={createPath}>
                <Plus aria-hidden />
                {t('home.create')}
              </Link>
            </Button>
          </Tooltip>
        </TopBarSlot>
      ) : null}
      <div className="mt-6">
        {rules.isPending ? (
          <RowsLoading />
        ) : rules.isError ? (
          <div className={gutter}>
            <LoadError error={rules.error} onRetry={rules.refetch} className="p-0 sm:p-0" />
          </div>
        ) : (
          <div className="grid gap-10">
            {admin && overview.data ? <OverviewStrip overview={overview.data} /> : null}
            {!admin && overview.data && !overview.data.model_configured ? (
              // The rules' amber states, said once for the whole page.
              <p className={cn(gutter, 'text-sm text-fg-muted')}>
                {t('overview.noModel')} {t('fix.askAdminModel')}
              </p>
            ) : null}
            {!canCreate ? (
              <p className={cn(gutter, 'text-sm text-fg-subtle')}>
                {scope ? t('home.readOnlyProject') : t('home.readOnly')}
              </p>
            ) : null}
            <RuleGroup
              id="rules-default"
              title={t('groups.default')}
              help={scope ? t('groups.defaultHelpProject') : t('groups.defaultHelp')}
              rules={defaults}
              stats={stats}
              ctx={ctx}
            />
            <CustomRules
              rules={custom}
              projects={projects}
              stats={stats}
              ctx={ctx}
              scope={scope}
              canCreate={canCreate}
            />
            {blocks.length ? (
              <RuleGroup
                id="rules-blocks"
                title={t('groups.blocks')}
                help={t('groups.blocksHelp')}
                rules={blocks}
                stats={stats}
                ctx={ctx}
              />
            ) : null}
            {admin && !scope ? <WebhooksSection workspace={workspace} /> : null}
          </div>
        )}
      </div>
    </div>
  )
}

function RowsLoading() {
  const { t } = useTranslation()
  return (
    <div aria-busy className="border-t border-border-strong">
      <span className="sr-only">{t('ui.loading')}</span>
      {[0, 1, 2, 3].map((index) => (
        <div key={index} className={cn(gutter, 'flex gap-4 border-b border-border py-4')}>
          <div className="grid flex-1 gap-2.5 pt-1">
            <Skeleton className="w-1/3" />
            <Skeleton className="w-5/6" />
            <Skeleton className="w-1/4" />
          </div>
          <Skeleton className="mt-1 h-4.5 w-7.5 rounded-full" />
        </div>
      ))}
    </div>
  )
}

/** For admins: what the rules did in the last 24 hours, and the model budget. */
function OverviewStrip({ overview }: { overview: Overview }) {
  const { t, i18n } = useTranslation('automations')
  const workspace = useCurrentWorkspace()
  const runs = overview.rules.reduce((sum, rule) => sum + (rule.runs_24h ?? 0), 0)
  const failures = overview.rules.reduce((sum, rule) => sum + (rule.failures_24h ?? 0), 0)
  const used = overview.model_calls_24h
  const budget = overview.model_call_budget
  const share = budget > 0 && used !== null ? Math.min(1, used / budget) : 0
  const cost = overview.cost_usd_24h === null ? null : Number(overview.cost_usd_24h)
  return (
    <section aria-label={t('overview.label')} className={cn(gutter, 'grid gap-3')}>
      <dl className="flex flex-wrap gap-x-8 gap-y-3">
        <div className="grid gap-0.5">
          <dt className="text-xs font-semibold text-fg-subtle">{t('overview.runs')}</dt>
          <dd className="font-display text-xl leading-tight font-semibold tabular-nums">
            {formatNumber(runs, i18n.language)}
          </dd>
        </div>
        <div className="grid gap-0.5">
          <dt className="text-xs font-semibold text-fg-subtle">{t('overview.failures')}</dt>
          <dd
            className={cn(
              'font-display text-xl leading-tight font-semibold tabular-nums',
              failures > 0 && 'text-danger-text',
            )}
          >
            {formatNumber(failures, i18n.language)}
          </dd>
        </div>
        {used === null ? null : (
          <div className="grid min-w-40 gap-0.5">
            <dt className="text-xs font-semibold text-fg-subtle">{t('overview.modelCalls')}</dt>
            <dd>
              <span className="font-display text-xl leading-tight font-semibold tabular-nums">
                {formatNumber(used, i18n.language)}
              </span>
              <span className="ml-1 text-sm text-fg-subtle tabular-nums">
                {t('overview.ofBudget', { budget: formatNumber(budget, i18n.language) })}
              </span>
              <span aria-hidden className="mt-2 block h-1 overflow-hidden rounded-full bg-muted">
                <span
                  className={cn(
                    'block h-full rounded-full transition-[width] duration-(--duration-base) ease-out',
                    share > 0.9 ? 'bg-danger' : 'bg-secondary',
                  )}
                  style={{ width: `${Math.max(share * 100, used > 0 ? 2 : 0)}%` }}
                />
              </span>
              {cost !== null ? (
                <span className="mt-1.5 block text-xs text-fg-subtle tabular-nums">
                  {t('overview.cost', { cost: formatCost(cost, i18n.language) })}
                </span>
              ) : null}
            </dd>
          </div>
        )}
      </dl>
      {!overview.model_configured ? (
        <p className="flex flex-wrap items-baseline gap-x-2 text-sm text-fg-muted">
          {t('overview.noModel')}
          <Link
            to={paths.settings(workspace.slug, 'models', 'ws.modelJobs')}
            className="font-semibold text-secondary-text hover:underline"
          >
            {t('fix.setUpModel')}
          </Link>
        </p>
      ) : null}
    </section>
  )
}

function GroupHead({ id, title, help }: { id: string; title: string; help?: string }) {
  return (
    <div className={cn(gutter, 'mb-2 flex flex-wrap items-baseline gap-x-3')}>
      <h2 id={id} className="font-display text-lg font-semibold tracking-heading">
        {title}
      </h2>
      {help ? <p className="text-sm text-fg-subtle">{help}</p> : null}
    </div>
  )
}

interface GroupProps {
  id: string
  title: string
  help?: string
  rules: Rule[]
  stats: Map<string, OverviewRule>
  ctx: SentenceContext
}

function RuleGroup({ id, title, help, rules, stats, ctx }: GroupProps) {
  if (!rules.length) return null
  return (
    <section aria-labelledby={id}>
      <GroupHead id={id} title={title} help={help} />
      <ul className="border-t border-border-strong">
        {rules.map((rule) => (
          <RuleRow key={rule.id} rule={rule} stat={stats.get(rule.id)} ctx={ctx} />
        ))}
      </ul>
    </section>
  )
}

/** The rules people wrote: by project once there is more than one place. */
function CustomRules({
  rules,
  projects,
  stats,
  ctx,
  scope,
  canCreate,
}: {
  rules: Rule[]
  projects: Project[]
  stats: Map<string, OverviewRule>
  ctx: SentenceContext
  /** A project's tab: its own rules, then the workspace-wide ones that also run in it. */
  scope: Project | null
  canCreate: boolean
}) {
  const { t } = useTranslation('automations')
  const workspace = useCurrentWorkspace()
  const placeLabel = useScopedPlaceLabel(scope, projects)
  if (!rules.length) {
    return (
      <section aria-labelledby="rules-custom">
        <GroupHead id="rules-custom" title={t('groups.custom')} />
        <div className={gutter}>
          <div className="rounded-lg border border-dashed border-border-strong px-5 py-6">
            <EmptyState
              icon={Workflow}
              title={scope ? t('empty.projectTitle') : t('empty.title')}
              description={
                canCreate
                  ? scope
                    ? t('empty.projectBody', { name: scope.name })
                    : t('empty.body')
                  : t('empty.bodyReadOnly')
              }
              actions={
                canCreate ? (
                  <Button asChild variant="secondary">
                    <Link to={automationPaths.create(workspace.slug, scope?.id)}>
                      <Plus aria-hidden />
                      {t('home.create')}
                    </Link>
                  </Button>
                ) : undefined
              }
            />
          </div>
        </div>
      </section>
    )
  }
  const order = scope ? [scope.id, null] : [null, ...projects.map((project) => project.id)]
  const scopes = order
    .map((place) => ({ scope: place, rules: rules.filter((rule) => rule.project_id === place) }))
    .filter((entry) => entry.rules.length > 0)
  if (!scope && scopes.length === 1 && scopes[0]!.scope === null) {
    return (
      <RuleGroup
        id="rules-custom"
        title={t('groups.custom')}
        rules={rules}
        stats={stats}
        ctx={ctx}
      />
    )
  }
  return (
    <section aria-labelledby="rules-custom" className="grid gap-6">
      <GroupHead id="rules-custom" title={t('groups.custom')} />
      {scopes.map(({ scope: place, rules: scoped }) => (
        <section key={place ?? 'workspace'} aria-label={placeLabel(place)}>
          <h3 className={cn(gutter, 'mb-1 text-xs font-semibold text-fg-subtle')}>
            {placeLabel(place)}
          </h3>
          <ul className="border-t border-border-strong">
            {scoped.map((rule) => (
              <RuleRow key={rule.id} rule={rule} stat={stats.get(rule.id)} ctx={ctx} />
            ))}
          </ul>
        </section>
      ))}
    </section>
  )
}

/** A group of rules in a project's tab says whether they are its own or the workspace's. */
function useScopedPlaceLabel(scope: Project | null, projects: Project[]) {
  const { t } = useTranslation('automations')
  return (place: string | null) =>
    scope
      ? place === null
        ? t('scope.alsoHere')
        : t('scope.thisProject')
      : projectLabel(place, projects, t)
}

function projectLabel(
  scope: string | null,
  projects: Project[],
  t: ReturnType<typeof useTranslation<'automations'>>['t'],
): string {
  if (scope === null) return t('scope.workspace')
  return projects.find((project) => project.id === scope)?.name ?? t('unknown.project')
}

function RuleRow({
  rule,
  stat,
  ctx,
}: {
  rule: Rule
  stat: OverviewRule | undefined
  ctx: SentenceContext
}) {
  const { t, i18n } = useTranslation('automations')
  const workspace = useCurrentWorkspace()
  const queryClient = useQueryClient()
  const notify = useToast()
  const now = useNow()
  const update = useUpdateRule()
  const segments = describeRule(rule, ctx)
  const name = ruleName(rule, t)

  /** Turns the rule on or off at once; the server confirms behind the scenes. */
  const setEnabled = (enabled: boolean, undoable = true) => {
    // The workspace list and a project's list share the rule: both change at once.
    const lists = { queryKey: automationKeys.rules(workspace.id) }
    const previous = queryClient.getQueriesData<Rule[]>(lists)
    queryClient.setQueriesData<Rule[]>(lists, (rules) =>
      rules?.map((item) =>
        item.id === rule.id
          ? {
              ...item,
              enabled,
              state: enabled ? (item.paused_at ? 'paused' : 'active') : 'disabled',
            }
          : item,
      ),
    )
    update.mutate(
      { ruleId: rule.id, enabled },
      {
        onSuccess: () => {
          if (!undoable) return
          notify({
            title: enabled ? t('toggle.on', { name }) : t('toggle.off', { name }),
            action: { label: t('toggle.undo'), onClick: () => setEnabled(!enabled, false) },
          })
        },
        onError: (error) => {
          for (const [key, data] of previous) queryClient.setQueryData(key, data)
          notify({ tone: 'error', title: t('toggle.failed'), description: errorMessage(error) })
        },
      },
    )
  }

  const pageId = rule.action.type === 'living_block' ? rule.action.page_id : null
  return (
    <li
      className={cn(
        gutter,
        'group/row relative flex items-start gap-4 border-b border-border py-4 transition-colors duration-(--duration-fast) ease-out hover:bg-subtle has-[a:focus-visible]:bg-subtle',
      )}
    >
      <div className="grid min-w-0 flex-1 gap-1.5">
        <div className="flex min-w-0 flex-wrap items-center gap-x-2 gap-y-1">
          <Link
            to={automationPaths.rule(workspace.slug, rule.id)}
            className="truncate font-semibold text-fg outline-none after:absolute after:inset-0 after:content-[''] focus-visible:after:shadow-[inset_2px_0_0_var(--color-focus)]"
          >
            {name}
          </Link>
          <RuleMarkers rule={rule} />
        </div>
        <p className="max-w-[72ch] text-sm leading-snug text-fg-muted">
          <SentenceView segments={segments} />
        </p>
        <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-fg-subtle tabular-nums">
          <StateLabel state={rule.state} />
          {stat?.last_run_at ? (
            <span className={cn(stat.last_status === 'failed' && 'text-danger-text')}>
              {stat.last_status === 'failed' ? t('meta.lastFailed') : t('meta.lastRun')}{' '}
              <When value={stat.last_run_at} now={now} />
            </span>
          ) : rule.enabled ? (
            <span>{t('meta.neverRan')}</span>
          ) : null}
          {rule.next_run_at && rule.state === 'active' ? (
            <span>
              {t('meta.nextRun')} <When value={rule.next_run_at} now={now} />
            </span>
          ) : null}
          {rule.waiting ? (
            <span className="font-medium text-warning-text">
              {rule.waiting.held
                ? t('waiting.row', {
                    count: rule.waiting.held,
                    number: formatNumber(rule.waiting.held, i18n.language),
                  })
                : t('waiting.rowAsked', {
                    count: rule.waiting.asked,
                    number: formatNumber(rule.waiting.asked, i18n.language),
                  })}
            </span>
          ) : null}
          {stat && (stat.failures_24h ?? 0) > 0 ? (
            <span className="text-danger-text">
              {t('meta.failures', { count: stat.failures_24h ?? 0 })}
            </span>
          ) : null}
        </div>
        {/* Waiting for a model is said once for the page, above the list: the status says the rest. */}
        {rule.state === 'paused' ? (
          <StateNote rule={rule} compact className="relative mt-1.5" />
        ) : null}
        {rule.is_default && rule.edited && rule.can_edit ? (
          <RestoreLink rule={rule} name={name} />
        ) : null}
      </div>
      <div className="relative flex shrink-0 items-center gap-1 pt-0.5">
        {rule.can_edit ? (
          <Switch
            checked={rule.enabled}
            onCheckedChange={(checked) => setEnabled(checked)}
            aria-label={t('toggle.label', { name })}
          />
        ) : (
          <span className="text-xs text-fg-subtle">
            {rule.enabled ? t('toggle.isOn') : t('toggle.isOff')}
          </span>
        )}
        {rule.can_edit ? <RuleMenu rule={rule} name={name} pageId={pageId} /> : null}
      </div>
    </li>
  )
}

function RestoreLink({ rule, name }: { rule: Rule; name: string }) {
  const { t } = useTranslation('automations')
  const [open, setOpen] = useState(false)
  return (
    <>
      <button
        type="button"
        onClick={() => setOpen(true)}
        className="relative mt-0.5 inline-flex w-fit cursor-pointer items-center gap-1 text-xs font-semibold text-secondary-text hover:underline"
      >
        <RotateCcw aria-hidden className="size-3" />
        {t('restore.action')}
      </button>
      <RestoreDialog rule={rule} name={name} open={open} onOpenChange={setOpen} />
    </>
  )
}

export function RestoreDialog({
  rule,
  name,
  open,
  onOpenChange,
}: {
  rule: Rule
  name: string
  open: boolean
  onOpenChange: (open: boolean) => void
}) {
  const { t } = useTranslation('automations')
  const notify = useToast()
  const restore = useRuleCommand('restore-default')
  const update = useUpdateRule()
  return (
    <ConfirmDialog
      open={open}
      onOpenChange={onOpenChange}
      title={t('restore.title', { name })}
      confirmLabel={t('restore.confirm')}
      pending={restore.isPending}
      error={restore.error}
      onConfirm={() =>
        restore.mutate(rule.id, {
          onSuccess: () => {
            onOpenChange(false)
            notify({
              title: t('restore.done'),
              action: {
                label: t('toggle.undo'),
                onClick: () =>
                  update.mutate({
                    ruleId: rule.id,
                    name: rule.name,
                    enabled: rule.enabled,
                    trigger: rule.trigger,
                    conditions: rule.conditions,
                    action: rule.action,
                  }),
              },
            })
          },
        })
      }
    >
      <p>{t('restore.body')}</p>
    </ConfirmDialog>
  )
}

function RuleMenu({ rule, name, pageId }: { rule: Rule; name: string; pageId: string | null }) {
  const { t } = useTranslation('automations')
  const workspace = useCurrentWorkspace()
  const navigate = useNavigate()
  const notify = useToast()
  const projects = useProjects(workspace.id).data ?? []
  const run = useRunNow()
  const remove = useDeleteRule()
  const [restoring, setRestoring] = useState(false)
  const [deleting, setDeleting] = useState(false)
  const project = projects.find((item) => item.id === rule.project_id)
  return (
    <>
      <DropdownMenu>
        <DropdownMenuTrigger asChild>
          <IconButton label={t('menu.label', { name })} icon={<Ellipsis aria-hidden />} />
        </DropdownMenuTrigger>
        <DropdownMenuContent align="end">
          <DropdownMenuItem
            icon={<Pencil aria-hidden />}
            onSelect={() => void navigate(automationPaths.edit(workspace.slug, rule.id))}
          >
            {t('menu.edit')}
          </DropdownMenuItem>
          {rule.action.type === 'webhook' ? null : (
            <DropdownMenuItem
              icon={<Play aria-hidden />}
              disabled={
                rule.state === 'disabled' ||
                rule.state === 'paused' ||
                (rule.action.type === 'database_action' && rule.action.operation === 'steps')
              }
              onSelect={() =>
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
              {t('menu.runNow')}
            </DropdownMenuItem>
          )}
          {pageId && project ? (
            <DropdownMenuItem
              icon={<FileText aria-hidden />}
              onSelect={() => void navigate(pagePaths.page(workspace.slug, project.slug, pageId))}
            >
              {t('menu.openPage')}
            </DropdownMenuItem>
          ) : null}
          {rule.is_default && rule.edited ? (
            <DropdownMenuItem icon={<RotateCcw aria-hidden />} onSelect={() => setRestoring(true)}>
              {t('restore.action')}
            </DropdownMenuItem>
          ) : null}
          {!rule.is_default ? (
            <>
              <DropdownMenuSeparator />
              <DropdownMenuItem
                danger
                icon={<Trash2 aria-hidden />}
                onSelect={() => setDeleting(true)}
              >
                {t('menu.delete')}
              </DropdownMenuItem>
            </>
          ) : null}
        </DropdownMenuContent>
      </DropdownMenu>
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
              setDeleting(false)
              notify({ title: t('delete.done', { name }) })
            },
          })
        }
      />
    </>
  )
}

export function DeleteDialog({
  rule,
  name,
  ...props
}: {
  rule: Rule
  name: string
  open: boolean
  onOpenChange: (open: boolean) => void
  pending: boolean
  error: unknown
  onConfirm: () => void
}) {
  const { t } = useTranslation('automations')
  return (
    <ConfirmDialog
      {...props}
      destructive
      title={t('delete.title', { name })}
      confirmLabel={t('delete.confirm')}
    >
      <p>
        {rule.action.type === 'living_block' || rule.action.type === 'digest'
          ? t('delete.bodyBlocks')
          : t('delete.body')}
      </p>
    </ConfirmDialog>
  )
}
