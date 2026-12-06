import { useMutation, useQueryClient } from '@tanstack/react-query'
import { ChevronRight, ExternalLink, Play, Trash2 } from 'lucide-react'
import { useMemo, useState } from 'react'
import type { FormEvent, ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { useNavigate } from 'react-router'
import { errorMessage } from '@/api/errors'
import { useLevels, useProjects, useWorkspaces } from '@/api/hooks'
import type { Level, Project } from '@/api/hooks'
import { ChoiceList } from '@/components/ChoiceList'
import { FormAlert } from '@/components/FormAlert'
import { levelName } from '@/components/LevelTag'
import { ListLoading } from '@/components/ListLoading'
import { LoadError } from '@/components/LoadError'
import { Button } from '@/components/ui/Button'
import {
  Dialog,
  DialogBody,
  DialogClose,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
} from '@/components/ui/Dialog'
import { FormField } from '@/components/ui/FormField'
import { iconSm } from '@/components/ui/icon'
import { Input } from '@/components/ui/Input'
import { useCurrentWorkspace } from '@/features/shell/WorkspaceContext'
import { cn } from '@/lib/cn'
import { formatNumber } from '@/lib/format'
import { webHref } from '@/lib/paths'
import { useToast } from '@/lib/toast'
import {
  decideUnrestricted,
  deleteConnection,
  forgetConnection,
  hasCapability,
  isBusy,
  runAction,
  sourceKeys,
  storeConnection,
  updateConnection,
  useAudience,
  useDeliveries,
  useInvalidateConnections,
  useRuns,
} from './api'
import type { Connection, ConnectorAction, Connector, Run, UnrestrictedItem } from './api'
import { irrelevantFields } from './connectors'
import { actionText } from './fieldText'
import { useSay } from './codes'
import { WebhookHelper } from './Guide'
import { When, useConnectorName, useNow } from './parts'
import { sourcePaths } from './paths'
import { SchemaForm, SecretForm, secretPayload } from './SchemaForm'
import { fieldsOf, initialValues, stableJson, toPayload, validate } from './formModel'
import type { FieldError, FormValues } from './formModel'
import { Destination } from './Routing'
import { IntervalSelect } from './SetupSteps'
import { AudiencePanel, TargetFields, assignableLevels } from './target'
import type { Target } from './target'

function SectionTitle({ children, lead }: { children: ReactNode; lead?: ReactNode }) {
  return (
    <div className="mb-4">
      <h2 className="font-display text-lg font-semibold tracking-heading">{children}</h2>
      {lead ? <p className="mt-0.5 max-w-(--measure) text-sm text-fg-muted">{lead}</p> : null}
    </div>
  )
}

// --- Runs ---------------------------------------------------------------------

const RUN_DOT: Record<Run['status'], string> = {
  running: 'bg-secondary motion-safe:animate-pulse',
  succeeded: 'bg-success',
  failed: 'bg-danger',
  interrupted: 'bg-warning',
  cancelled: 'bg-fg-subtle',
}

function duration(run: Run): number | null {
  if (!run.finished_at) return null
  return Math.max(0, new Date(run.finished_at).getTime() - new Date(run.started_at).getTime())
}

export function RunsSection({ connection }: { connection: Connection }) {
  const { t } = useTranslation('sources')
  const runs = useRuns(connection.id, isBusy(connection))
  const now = useNow()
  const items = runs.data?.pages.flatMap((page) => page.items) ?? []
  return (
    <section aria-labelledby="runs-title">
      <SectionTitle lead={t('runs.lead')}>
        <span id="runs-title">{t('runs.title')}</span>
      </SectionTitle>
      {runs.isPending ? (
        <ListLoading rows={4} />
      ) : runs.isError ? (
        <LoadError error={runs.error} onRetry={runs.refetch} className="p-0 sm:p-0" />
      ) : items.length === 0 ? (
        <p className="border-y border-border py-5 text-sm text-fg-muted">{t('runs.empty')}</p>
      ) : (
        <>
          <ol className="border-t border-border">
            {items.map((run) => (
              <RunRow key={run.id} run={run} now={now} />
            ))}
          </ol>
          {runs.hasNextPage ? (
            <Button
              className="mt-4"
              loading={runs.isFetchingNextPage}
              onClick={() => void runs.fetchNextPage()}
            >
              {t('runs.more')}
            </Button>
          ) : null}
        </>
      )}
    </section>
  )
}

function RunRow({ run, now }: { run: Run; now: number }) {
  const { t, i18n } = useTranslation('sources')
  const say = useSay()
  const message = run.message ? say(run.message_code, run.message_params, run.message) : null
  const number = (value: number) => formatNumber(value, i18n.language)
  const took = duration(run)
  // Whoever cannot read everything the source imports gets no totals, only the server's sentence.
  const withheld = run.seen === null
  const counts = (['created', 'updated', 'deleted', 'skipped', 'failed'] as const).filter(
    (key) => (run[key] ?? 0) > 0,
  )
  const summary = withheld
    ? (message ?? (run.status === 'running' ? t('runs.starting') : null))
    : (run.seen ?? 0) > 0 || counts.length
      ? [
          t('runs.seen', { count: run.seen ?? 0, formatted: number(run.seen ?? 0) }),
          ...counts.map((key) =>
            t(`runs.counts.${key}`, { count: run[key] ?? 0, formatted: number(run[key] ?? 0) }),
          ),
        ].join(' · ')
      : run.status === 'running'
        ? t('runs.starting')
        : t('runs.nothing')
  return (
    <li className="grid gap-1.5 border-b border-border py-3 text-sm">
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
        <span className="inline-flex items-center gap-2 font-semibold">
          <span aria-hidden className={cn('size-2 rounded-full', RUN_DOT[run.status])} />
          {t(`runs.status.${run.status}`)}
        </span>
        <span className="text-fg-muted">
          {t(`runs.trigger.${run.trigger}`)}
          {run.full ? ` · ${t('runs.full')}` : ''}
        </span>
        <span className="ml-auto text-xs text-fg-subtle tabular-nums">
          <When value={run.started_at} now={now} />
          {took !== null
            ? ` · ${t('runs.took', { count: Math.max(1, Math.round(took / 1000)) })}`
            : ''}
        </span>
      </div>
      {summary ? (
        <p
          className={cn(
            'tabular-nums',
            withheld && run.status === 'failed' ? 'text-danger-text' : 'text-fg-muted',
          )}
        >
          {summary}
        </p>
      ) : null}
      {!withheld && message && run.status !== 'succeeded' ? (
        <p className={run.status === 'failed' ? 'text-danger-text' : 'text-fg-muted'}>{message}</p>
      ) : null}
      {run.errors.length ? (
        <details className="group/errors">
          <summary className="inline-flex cursor-pointer items-center gap-1 text-xs font-semibold text-fg-muted select-none hover:text-fg [&::-webkit-details-marker]:hidden">
            <ChevronRight
              aria-hidden
              className={cn(
                iconSm,
                'transition-transform duration-(--duration-fast) group-open/errors:rotate-90',
              )}
            />
            {t('runs.errors', { count: run.errors.length })}
          </summary>
          <ul className="mt-2 grid gap-1 border-l border-border pl-3 text-xs">
            {run.errors.map((error, index) => (
              <li key={index} className="text-fg-muted">
                {error.external_id ? (
                  <code className="mr-1.5 font-mono text-fg">{error.external_id}</code>
                ) : null}
                {say(error.code, error.params, error.message)}
              </li>
            ))}
          </ul>
        </details>
      ) : null}
    </li>
  )
}

// --- Webhook deliveries -----------------------------------------------------------

export function DeliveriesSection({
  connection,
  connector,
}: {
  connection: Connection
  connector: Connector
}) {
  const { t } = useTranslation('sources')
  const say = useSay()
  const deliveries = useDeliveries(connection.id, 10_000)
  const now = useNow()
  return (
    <div className="grid gap-10">
      <WebhookHelper connection={connection} connector={connector} />
      <section aria-labelledby="deliveries-title">
        <SectionTitle lead={t('deliveries.lead')}>
          <span id="deliveries-title">{t('deliveries.title')}</span>
        </SectionTitle>
        {deliveries.isPending ? (
          <ListLoading rows={3} />
        ) : deliveries.isError ? (
          <LoadError error={deliveries.error} onRetry={deliveries.refetch} className="p-0 sm:p-0" />
        ) : deliveries.data.length === 0 ? (
          <p className="border-y border-border py-5 text-sm text-fg-muted">
            {t('deliveries.empty')}
          </p>
        ) : (
          <ol className="border-t border-border">
            {deliveries.data.map((delivery) => (
              <li
                key={delivery.id}
                className="grid gap-1 border-b border-border py-2.5 text-sm sm:grid-cols-[8rem_9rem_minmax(0,1fr)] sm:items-baseline sm:gap-4"
              >
                <span className="text-xs text-fg-subtle tabular-nums">
                  <When value={delivery.received_at} now={now} />
                </span>
                <span
                  className={cn(
                    'inline-flex items-center gap-2 font-medium',
                    delivery.status === 'rejected' && 'text-danger-text',
                  )}
                >
                  <span
                    aria-hidden
                    className={cn(
                      'size-2 rounded-full',
                      delivery.status === 'processed'
                        ? 'bg-success'
                        : delivery.status === 'rejected'
                          ? 'bg-danger'
                          : delivery.status === 'pending'
                            ? 'bg-secondary motion-safe:animate-pulse'
                            : 'bg-fg-subtle',
                    )}
                  />
                  {t(`deliveries.status.${delivery.status}`)}
                </span>
                <span className="min-w-0 truncate text-fg-muted">
                  {(delivery.message
                    ? say(delivery.message_code, delivery.message_params, delivery.message)
                    : null) ??
                    (delivery.event_count === null
                      ? ''
                      : t('deliveries.events', { count: delivery.event_count }))}
                </span>
              </li>
            ))}
          </ol>
        )}
      </section>
    </div>
  )
}

// --- Items the source no longer restricts --------------------------------------------

export function RestrictedSection({
  connection,
  items,
}: {
  connection: Connection
  items: UnrestrictedItem[]
}) {
  const { t } = useTranslation('sources')
  const queryClient = useQueryClient()
  const notify = useToast()
  const decide = useMutation({
    mutationFn: ({ item, decision }: { item: UnrestrictedItem; decision: 'accept' | 'keep' }) =>
      decideUnrestricted(connection.id, item.item_id, decision),
    onMutate: ({ item }) => {
      queryClient.setQueryData<UnrestrictedItem[]>(sourceKeys.unrestricted(connection.id), (list) =>
        list?.filter((entry) => entry.item_id !== item.item_id),
      )
    },
    onSuccess: (_, { item, decision }) =>
      notify({
        title: t(`restricted.done.${decision}`, { title: item.title ?? t('restricted.untitled') }),
      }),
    onError: (error) => {
      void queryClient.invalidateQueries({ queryKey: sourceKeys.unrestricted(connection.id) })
      notify({ tone: 'error', title: t('restricted.failed'), description: errorMessage(error) })
    },
  })
  return (
    <section aria-labelledby="restricted-title">
      <SectionTitle lead={t('restricted.lead')}>
        <span id="restricted-title">{t('restricted.title')}</span>
      </SectionTitle>
      {items.length === 0 ? (
        <p className="text-sm text-fg-muted">{t('restricted.empty')}</p>
      ) : (
        <ul className="border-t border-border">
          {items.map((item) => (
            <RestrictedRow
              key={item.item_id}
              item={item}
              onDecide={(decision) => decide.mutate({ item, decision })}
            />
          ))}
        </ul>
      )}
    </section>
  )
}

/** One item to decide on, with where it is and the level accepting lowers it to. */
function RestrictedRow({
  item,
  onDecide,
}: {
  item: UnrestrictedItem
  onDecide: (decision: 'accept' | 'keep') => void
}) {
  const { t } = useTranslation('sources')
  const { t: tCommon } = useTranslation()
  const now = useNow()
  // Routing may have filed it in another workspace: its levels are that workspace's.
  const known = useWorkspaces().some((workspace) => workspace.id === item.workspace_id)
  const levels = useLevels(known ? item.workspace_id : undefined).data ?? []
  const name = (rank: number) => {
    const level = levels.find((entry) => entry.rank === rank)
    return level ? levelName(level, tCommon) : String(rank)
  }
  // The source gives the address: only a web one is opened.
  const href = webHref(item.url)
  return (
    <li className="flex flex-wrap items-center gap-x-4 gap-y-2 border-b border-border py-3">
      <div className="grid min-w-0 flex-1 basis-60 gap-0.5">
        {href ? (
          <a
            href={href}
            target="_blank"
            rel="noreferrer"
            className="inline-flex min-w-0 items-center gap-1.5 font-medium hover:underline"
          >
            <span className="truncate">{item.title ?? t('restricted.untitled')}</span>
            <ExternalLink aria-hidden className={cn(iconSm, 'shrink-0 text-fg-subtle')} />
          </a>
        ) : (
          <span className="truncate font-medium">{item.title ?? t('restricted.untitled')}</span>
        )}
        <span className="text-xs text-fg-subtle">
          {t('restricted.in')}{' '}
          <Destination workspaceId={item.workspace_id} projectId={item.project_id} />
          {item.lifted_at ? (
            <>
              {' · '}
              {t('restricted.lifted')} <When value={item.lifted_at} now={now} />
            </>
          ) : null}
        </span>
      </div>
      <div className="flex gap-2">
        <Button size="sm" onClick={() => onDecide('keep')}>
          {t('restricted.keep', { level: name(item.level_rank) })}
        </Button>
        <Button size="sm" variant="primary" onClick={() => onDecide('accept')}>
          {item.proposed_level_rank === null
            ? t('restricted.reviewed')
            : t('restricted.accept', { level: name(item.proposed_level_rank) })}
        </Button>
      </div>
    </li>
  )
}

// --- Actions ----------------------------------------------------------------------

export function ActionsSection({
  connection,
  connector,
}: {
  connection: Connection
  connector: Connector
}) {
  const { t } = useTranslation('sources')
  const name = useConnectorName()(connector.key, connector.name)
  return (
    <section aria-labelledby="actions-title">
      <SectionTitle lead={t('actions.lead', { source: name })}>
        <span id="actions-title">{t('actions.title')}</span>
      </SectionTitle>
      <div className="grid gap-3">
        {connector.actions.map((action) => (
          <ActionCard
            key={action.name}
            connection={connection}
            connector={connector}
            action={action}
          />
        ))}
      </div>
    </section>
  )
}

function ActionCard({
  connection,
  connector,
  action,
}: {
  connection: Connection
  connector: Connector
  action: ConnectorAction
}) {
  const { t, i18n } = useTranslation('sources')
  const text = actionText(i18n.language, connector.key, action)
  const fields = useMemo(() => fieldsOf(action.input_schema), [action])
  const [values, setValues] = useState<FormValues>(() => initialValues(fields))
  const [errors, setErrors] = useState<Record<string, FieldError>>({})
  const run = useMutation({
    mutationFn: () => runAction(connection.id, action.name, toPayload(fields, values)),
  })
  const submit = (event: FormEvent) => {
    event.preventDefault()
    const found = validate(fields, values)
    setErrors(found)
    if (Object.keys(found).length === 0) run.mutate()
  }
  return (
    <details className="group/action rounded-md border border-border bg-surface open:border-border-strong">
      <summary className="flex cursor-pointer items-start gap-3 px-4 py-3 select-none [&::-webkit-details-marker]:hidden">
        <ChevronRight
          aria-hidden
          className="mt-0.5 text-fg-subtle transition-transform duration-(--duration-fast) group-open/action:rotate-90"
        />
        <span className="grid gap-0.5">
          <span className="font-semibold">{text.title}</span>
          <span className="text-sm text-fg-muted">{text.help}</span>
        </span>
      </summary>
      <form noValidate onSubmit={submit} className="grid gap-5 border-t border-border px-4 py-4">
        <SchemaForm
          connector={connector.key}
          scope={{ kind: 'action', action: action.name }}
          fields={fields}
          values={values}
          onChange={setValues}
          errors={errors}
        />
        {run.isError ? <FormAlert>{errorMessage(run.error)}</FormAlert> : null}
        {run.isSuccess ? <ActionOutput output={run.data.output} /> : null}
        <div>
          <Button type="submit" variant="primary" loading={run.isPending}>
            <Play aria-hidden />
            {t('actions.run')}
          </Button>
        </div>
      </form>
    </details>
  )
}

function ActionOutput({ output }: { output: Record<string, unknown> }) {
  const { t } = useTranslation('sources')
  const entries = Object.entries(output)
  return (
    <div role="status" className="grid gap-2 rounded-md bg-success-soft px-3 py-2.5 text-sm">
      <p className="font-semibold text-success-text">{t('actions.done')}</p>
      {entries.length ? (
        <dl className="grid gap-1 sm:grid-cols-[8rem_minmax(0,1fr)]">
          {entries.map(([key, value]) => (
            <div key={key} className="contents">
              <dt className="text-xs font-semibold text-fg-subtle">{key.replace(/_/g, ' ')}</dt>
              <dd className="min-w-0 truncate">
                {typeof value === 'string' && /^https?:\/\//.test(value) ? (
                  <a
                    href={value}
                    target="_blank"
                    rel="noreferrer"
                    className="text-secondary-text underline"
                  >
                    {value}
                  </a>
                ) : (
                  String(typeof value === 'object' ? JSON.stringify(value) : value)
                )}
              </dd>
            </div>
          ))}
        </dl>
      ) : null}
    </div>
  )
}

// --- Settings ----------------------------------------------------------------------

export function SettingsSection({
  connection,
  connector,
  projects,
  levels,
}: {
  connection: Connection
  connector: Connector
  projects: Project[]
  levels: Level[]
}) {
  const { t } = useTranslation('sources')
  const workspace = useCurrentWorkspace()
  const queryClient = useQueryClient()
  const notify = useToast()
  const fields = useMemo(() => fieldsOf(connector.config_schema), [connector])
  // An instance connection may have no default project yet: none is chosen.
  const savedTarget: Target = {
    projectId: connection.project_id ?? '',
    levelRank: connection.level_rank ?? 0,
    private: connection.private,
  }
  const [name, setName] = useState(connection.name)
  const [target, setTarget] = useState<Target>(savedTarget)
  const [config, setConfig] = useState<FormValues>(() => initialValues(fields, connection.config))
  const [secrets, setSecrets] = useState<Record<string, string>>({})
  const [cleared, setCleared] = useState<string[]>([])
  const [errors, setErrors] = useState<Record<string, FieldError>>({})
  const [confirming, setConfirming] = useState(false)

  const irrelevant = irrelevantFields(connector.key, config)
  const configPayload = toPayload(fields, config)
  // Compared through the same form model: the stored config also holds defaults
  // the form leaves out (an empty branch), which would never count as saved.
  const configChanged =
    stableJson(configPayload) !==
    stableJson(toPayload(fields, initialValues(fields, connection.config)))
  const retarget =
    target.projectId !== savedTarget.projectId ||
    target.levelRank !== savedTarget.levelRank ||
    target.private !== savedTarget.private
  const secretChanges = secretPayload(secrets, cleared)
  const dirty =
    name.trim() !== connection.name ||
    retarget ||
    configChanged ||
    Object.keys(secretChanges).length > 0

  const save = useMutation({
    mutationFn: () =>
      updateConnection(connection.id, {
        ...(name.trim() !== connection.name ? { name: name.trim() } : {}),
        ...(configChanged ? { config: configPayload } : {}),
        ...(Object.keys(secretChanges).length ? { secrets: secretChanges } : {}),
        ...(retarget
          ? {
              project_id: target.projectId,
              level_rank: target.levelRank,
              ...(connection.scope === 'personal' ? { private: target.private } : {}),
            }
          : {}),
      }),
    onSuccess: (saved) => {
      storeConnection(queryClient, saved)
      void queryClient.invalidateQueries({ queryKey: sourceKeys.audience(saved.id) })
      setSecrets({})
      setCleared([])
      setConfirming(false)
      setConfig(initialValues(fields, saved.config))
      notify({ title: t('settings.saved') })
    },
  })
  const interval = useMutation({
    mutationFn: (minutes: number) =>
      updateConnection(connection.id, { sync_interval_minutes: minutes }),
    onSuccess: (saved) => {
      storeConnection(queryClient, saved)
      notify({ title: t('settings.saved') })
    },
    onError: (error) =>
      notify({ tone: 'error', title: t('settings.failed'), description: errorMessage(error) }),
  })

  const submit = (event: FormEvent) => {
    event.preventDefault()
    const found = validate(fields, config)
    setErrors(found)
    if (Object.keys(found).length || !name.trim()) return
    if (retarget) setConfirming(true)
    else save.mutate()
  }

  return (
    <div className="grid gap-12">
      <form noValidate onSubmit={submit} className="grid gap-10">
        <section className="grid max-w-(--measure) gap-5">
          <SectionTitle>{t('settings.general')}</SectionTitle>
          <FormField
            label={t('basics.name')}
            error={name.trim() ? undefined : t('form.errors.required')}
          >
            <Input value={name} maxLength={120} onChange={(event) => setName(event.target.value)} />
          </FormField>
          <TargetFields
            workspace={workspace}
            projects={projects}
            levels={assignableLevels(levels, workspace)}
            value={target}
            onChange={setTarget}
            canBePrivate={connection.scope === 'personal'}
          />
          {retarget ? <p className="text-sm text-fg-muted">{t('settings.retargetNote')}</p> : null}
        </section>

        {connector.secret_fields.length ? (
          <section className="grid max-w-(--measure) gap-5">
            <SectionTitle lead={t('settings.credentialsLead')}>
              {t('connect.credentials')}
            </SectionTitle>
            <SecretForm
              connector={connector.key}
              fields={connector.secret_fields.filter((field) => !irrelevant.includes(field.name))}
              saved={connection.secrets}
              values={secrets}
              onChange={setSecrets}
              cleared={cleared}
              onClear={(secret: string, clear: boolean) =>
                setCleared((list) =>
                  clear ? [...list, secret] : list.filter((item) => item !== secret),
                )
              }
            />
          </section>
        ) : null}

        {fields.length ? (
          <section className="grid max-w-(--measure) gap-5">
            <SectionTitle
              lead={hasCapability(connector, 'pull') ? t('settings.configLead') : undefined}
            >
              {t('connect.settings')}
            </SectionTitle>
            <SchemaForm
              connector={connector.key}
              scope={{ kind: 'config' }}
              fields={fields}
              values={config}
              onChange={setConfig}
              errors={errors}
              hidden={irrelevant}
              collapseAdvanced
            />
          </section>
        ) : null}

        {save.isError && !confirming ? <FormAlert>{errorMessage(save.error)}</FormAlert> : null}
        <div className="sticky bottom-0 -mx-1 flex flex-wrap items-center gap-2 border-t border-border bg-surface px-1 py-3">
          <Button
            type="submit"
            variant="primary"
            disabled={!dirty}
            loading={save.isPending && !confirming}
          >
            {retarget ? t('settings.reviewAndSave') : t('settings.save')}
          </Button>
          {dirty ? (
            <Button
              variant="ghost"
              onClick={() => {
                setName(connection.name)
                setTarget(savedTarget)
                setConfig(initialValues(fields, connection.config))
                setSecrets({})
                setCleared([])
                setErrors({})
              }}
            >
              {t('settings.discard')}
            </Button>
          ) : (
            <span className="text-xs text-fg-subtle">{t('settings.upToDate')}</span>
          )}
        </div>
      </form>

      {hasCapability(connector, 'pull') ? (
        <section className="grid max-w-(--measure) gap-4">
          <SectionTitle>{t('settings.schedule')}</SectionTitle>
          <IntervalSelect
            value={interval.isPending ? interval.variables : connection.sync_interval_minutes}
            onChange={(minutes) => interval.mutate(minutes)}
            disabled={interval.isPending}
          />
        </section>
      ) : null}

      <DangerZone connection={connection} />

      <RetargetDialog
        open={confirming}
        onOpenChange={setConfirming}
        connection={connection}
        target={target}
        levels={levels}
        pending={save.isPending}
        error={save.error}
        onConfirm={() => save.mutate()}
      />
    </div>
  )
}

/** Widening is explicit: the new audience, next to the current one, before saving. */
function RetargetDialog({
  open,
  onOpenChange,
  connection,
  target,
  levels,
  pending,
  error,
  onConfirm,
}: {
  open: boolean
  onOpenChange: (open: boolean) => void
  connection: Connection
  target: Target
  levels: Level[]
  pending: boolean
  error: unknown
  onConfirm: () => void
}) {
  const { t } = useTranslation('sources')
  const workspace = useCurrentWorkspace()
  const current = useAudience(open ? connection.id : undefined)
  const next = useAudience(open ? connection.id : undefined, {
    project_id: target.projectId,
    level_rank: target.levelRank,
    ...(connection.scope === 'personal' ? { private: target.private } : {}),
  })
  const gained = (next.data?.total ?? 0) - (current.data?.total ?? 0)
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="w-140">
        <DialogHeader title={t('retarget.title')} />
        <DialogBody>
          <DialogDescription>{t('retarget.lead')}</DialogDescription>
          {next.isError ? (
            <FormAlert>{errorMessage(next.error)}</FormAlert>
          ) : (
            <AudiencePanel audience={next.data} levels={levels} workspace={workspace} />
          )}
          {current.data && next.data ? (
            <p className="text-sm">
              {gained > 0
                ? t('retarget.gained', { count: gained })
                : gained < 0
                  ? t('retarget.lost', { count: -gained })
                  : t('retarget.same')}
            </p>
          ) : null}
          <p className="text-xs text-fg-subtle">{t('retarget.note')}</p>
          {error ? <FormAlert>{errorMessage(error)}</FormAlert> : null}
        </DialogBody>
        <DialogFooter>
          <DialogClose asChild>
            <Button>{t('ui.cancel', { ns: 'common' })}</Button>
          </DialogClose>
          <Button variant="primary" loading={pending} disabled={!next.data} onClick={onConfirm}>
            {t('retarget.confirm')}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}

// --- Danger zone ---------------------------------------------------------------------

function DangerZone({ connection }: { connection: Connection }) {
  const { t, i18n } = useTranslation('sources')
  const workspace = useCurrentWorkspace()
  const projects = useProjects(workspace.id).data ?? []
  const navigate = useNavigate()
  const queryClient = useQueryClient()
  const invalidate = useInvalidateConnections()
  const notify = useToast()
  const [open, setOpen] = useState(false)
  const [items, setItems] = useState<'keep' | 'purge'>('keep')
  const remove = useMutation({
    mutationFn: () => deleteConnection(connection.id, items),
    onSuccess: () => {
      forgetConnection(queryClient, connection)
      void invalidate(connection.workspace_id)
      notify({ title: t('delete.done', { name: connection.name }) })
      // Back to the Sources tab of the project it fed.
      void navigate(
        sourcePaths.list(
          workspace.slug,
          projects.find((project) => project.id === connection.project_id)?.slug,
        ),
      )
    },
  })
  const count = formatNumber(connection.health.item_count, i18n.language)
  return (
    <section
      aria-labelledby="danger-title"
      className="grid max-w-(--measure) gap-3 border-t border-border pt-8"
    >
      <h2 id="danger-title" className="font-display text-lg font-semibold tracking-heading">
        {t('delete.zone')}
      </h2>
      <p className="text-sm text-fg-muted">{t('delete.lead')}</p>
      <div>
        <Button variant="secondary" className="text-danger-text" onClick={() => setOpen(true)}>
          <Trash2 aria-hidden />
          {t('delete.action')}
        </Button>
      </div>
      <Dialog open={open} onOpenChange={setOpen}>
        <DialogContent className="w-130">
          <DialogHeader title={t('delete.title', { name: connection.name })} />
          <DialogBody>
            <DialogDescription>{t('delete.body')}</DialogDescription>
            <ChoiceList
              legend={t('delete.items', { count: connection.health.item_count, formatted: count })}
              value={items}
              onValueChange={setItems}
              choices={[
                { value: 'keep', label: t('delete.keep'), description: t('delete.keepHelp') },
                { value: 'purge', label: t('delete.purge'), description: t('delete.purgeHelp') },
              ]}
            />
            {connection.health.running ? (
              <p className="text-sm text-warning-text">{t('delete.running')}</p>
            ) : null}
            {remove.isError ? <FormAlert>{errorMessage(remove.error)}</FormAlert> : null}
          </DialogBody>
          <DialogFooter>
            <DialogClose asChild>
              <Button>{t('ui.cancel', { ns: 'common' })}</Button>
            </DialogClose>
            <Button
              variant="destructive"
              loading={remove.isPending}
              onClick={() => remove.mutate()}
            >
              {items === 'purge' ? t('delete.confirmPurge') : t('delete.confirmKeep')}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </section>
  )
}
