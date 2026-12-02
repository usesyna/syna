import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { ArrowLeft, CircleCheck, ExternalLink, PartyPopper, RefreshCw } from 'lucide-react'
import { useEffect, useMemo, useRef, useState } from 'react'
import type { FormEvent, ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { errorMessage } from '@/api/errors'
import { useProjects } from '@/api/hooks'
import type { Level, Project, Workspace } from '@/api/hooks'
import { FormAlert } from '@/components/FormAlert'
import { Button } from '@/components/ui/Button'
import { Checkbox } from '@/components/ui/Checkbox'
import { FormField } from '@/components/ui/FormField'
import { iconSm } from '@/components/ui/icon'
import { SearchField, Select } from '@/components/ui/Input'
import { Skeleton } from '@/components/ui/Skeleton'
import { cn } from '@/lib/cn'
import { formatNumber } from '@/lib/format'
import {
  checkConnection,
  connectionCall,
  createConnection,
  createInstanceConnection,
  discoverConnection,
  estimateConnection,
  hasCapability,
  sourceKeys,
  storeConnection,
  updateConnection,
  useAudience,
  useConnection,
  useInvalidateConnections,
} from './api'
import type { Connection, Connector, SetupStep } from './api'
import { guideOf, irrelevantFields } from './connectors'
import { Guide, WebhookHelper } from './Guide'
import { useSay } from './codes'
import { HealthLabel, ProblemNote, TargetLine, useConnectorName } from './parts'
import { sourcePaths } from './paths'
import { connectionPath } from './scope'
import { SchemaForm, SecretForm, missingSecrets, secretPayload } from './SchemaForm'
import { fieldsOf, toPayload, validate } from './formModel'
import type { FieldError, FieldSpec, FormValues } from './formModel'
import type { Basics, StepId } from './SetupPage'
import { StepFrame } from './SetupPage'
import { AudiencePanel } from './target'
import { CAPTURE_CONNECTOR, CaptureAddressSection } from './CaptureAddress'

// --- Connect: credentials, settings and the check -------------------------------

interface ConnectStepProps {
  workspace: Workspace
  connector: Connector
  fields: FieldSpec[]
  basics: Basics
  config: FormValues
  onConfigChange: (config: FormValues) => void
  draft: Connection | undefined
  onDraft: (connection: Connection) => void
  onBack: () => void
  onDone: () => void
}

export function ConnectStep({
  workspace,
  connector,
  fields,
  basics,
  config,
  onConfigChange,
  draft,
  onDraft,
  onBack,
  onDone,
}: ConnectStepProps) {
  const { t } = useTranslation('sources')
  const queryClient = useQueryClient()
  const [secrets, setSecrets] = useState<Record<string, string>>({})
  const [errors, setErrors] = useState<Record<string, FieldError>>({})
  const [secretErrors, setSecretErrors] = useState<Record<string, boolean>>({})
  const [result, setResult] = useState<{ step: SetupStep; signature: string } | null>(null)
  const resultRef = useRef<HTMLDivElement>(null)
  const discovery = hasCapability(connector, 'discovery') && connector.discovery_field
  const irrelevant = irrelevantFields(connector.key, config)
  // The setting that picks the sign-in method or provider comes first: the rest depends on it.
  const variantField = guideOf(connector.key)?.variantField
  const leading = fields.filter((field) => field.path === variantField)
  const hidden = [
    ...(discovery ? [connector.discovery_field!] : []),
    ...irrelevant,
    ...(variantField ? [variantField] : []),
  ]
  const shown = fields.filter((field) => !hidden.includes(field.path))
  const secretFields = connector.secret_fields.filter((field) => !irrelevant.includes(field.name))
  const payload = toPayload(fields, config)
  const typedSecrets = secretPayload(secrets)
  // What the check is about: a change after it calls for a new one.
  const signature = JSON.stringify([basics, payload, Object.keys(typedSecrets)])
  const changed = !result || result.signature !== signature || Object.keys(typedSecrets).length > 0
  const passed = result?.step.ok === true && !changed

  const save = useMutation({
    mutationFn: async () => {
      const target = {
        project_id: basics.target.projectId,
        level_rank: basics.target.levelRank,
        private: basics.scope === 'personal' ? basics.target.private : undefined,
      }
      let connection = draft
      const instance = basics.scope === 'instance'
      if (!connection && instance) {
        // Everything waits in this workspace to be sorted until rules are written.
        connection = await createInstanceConnection({
          connector: connector.key,
          name: basics.name.trim(),
          workspace_id: workspace.id,
          config: payload,
          secrets: typedSecrets,
        })
      } else if (!connection) {
        connection = await createConnection(workspace.id, {
          connector: connector.key,
          name: basics.name.trim(),
          scope: basics.scope === 'personal' ? 'personal' : 'shared',
          ...target,
          config: payload,
          secrets: typedSecrets,
        })
      } else if (connection.state === 'draft') {
        connection = await updateConnection(connection.id, {
          name: basics.name.trim(),
          ...(instance ? {} : target),
          config: payload,
          ...(Object.keys(typedSecrets).length ? { secrets: typedSecrets } : {}),
        })
      }
      storeConnection(queryClient, connection)
      if (!draft) onDraft(connection)
      setSecrets({})
      return { connection, step: await checkConnection(connection.id) }
    },
    onSuccess: ({ step }) => {
      setResult({ step, signature: JSON.stringify([basics, payload, []]) })
    },
  })

  useEffect(() => {
    if (result) resultRef.current?.focus()
  }, [result])

  const submit = (event: FormEvent) => {
    event.preventDefault()
    if (passed) {
      onDone()
      return
    }
    const formErrors = validate([...leading, ...shown], config)
    const missing = missingSecrets(
      connector.secret_fields.filter((field) => !irrelevant.includes(field.name)),
      draft?.secrets ?? {},
      secrets,
    )
    setErrors(formErrors)
    setSecretErrors(missing)
    if (Object.keys(formErrors).length || Object.keys(missing).length) return
    save.mutate()
  }

  return (
    <StepFrame
      title={t('connect.title')}
      lead={t('connect.lead', { name: basics.name })}
      onSubmit={submit}
      aside={<Guide connector={connector} config={config} />}
      footer={
        <>
          {passed ? (
            <Button type="submit" variant="primary">
              {t('setup.continue')}
            </Button>
          ) : (
            <Button type="submit" variant="primary" loading={save.isPending}>
              {draft && !changed ? t('connect.checkAgain') : t('connect.saveAndCheck')}
            </Button>
          )}
          <Button variant="ghost" onClick={onBack}>
            <ArrowLeft aria-hidden />
            {t('setup.back')}
          </Button>
          {save.isPending ? (
            <span role="status" className="text-sm text-fg-subtle">
              {t('connect.checking', { source: connector.name })}
            </span>
          ) : null}
        </>
      }
    >
      {leading.length ? (
        <SchemaForm
          connector={connector.key}
          scope={{ kind: 'config' }}
          fields={leading}
          values={config}
          onChange={(values) => {
            onConfigChange(values)
            setErrors({})
          }}
          errors={errors}
        />
      ) : null}
      {secretFields.length > 0 ? (
        <section aria-labelledby="connect-credentials" className="grid gap-4">
          <h3 id="connect-credentials" className="text-sm font-semibold text-fg-subtle">
            {t('connect.credentials')}
          </h3>
          <SecretForm
            connector={connector.key}
            fields={secretFields}
            saved={draft?.secrets ?? {}}
            values={secrets}
            onChange={(values) => {
              setSecrets(values)
              setSecretErrors({})
            }}
            errors={secretErrors}
          />
        </section>
      ) : null}
      {shown.length > 0 ? (
        <section aria-labelledby="connect-settings" className="grid gap-4">
          <h3 id="connect-settings" className="text-sm font-semibold text-fg-subtle">
            {t('connect.settings')}
          </h3>
          <SchemaForm
            connector={connector.key}
            scope={{ kind: 'config' }}
            fields={fields}
            hidden={hidden}
            values={config}
            onChange={(values) => {
              onConfigChange(values)
              setErrors({})
            }}
            errors={errors}
            collapseAdvanced
          />
        </section>
      ) : null}
      <div ref={resultRef} tabIndex={-1} aria-live="polite" className="outline-none">
        {save.isError ? <FormAlert>{errorMessage(save.error)}</FormAlert> : null}
        {result && !save.isPending ? <CheckResult step={result.step} stale={changed} /> : null}
      </div>
    </StepFrame>
  )
}

function CheckResult({ step, stale }: { step: SetupStep; stale: boolean }) {
  const { t } = useTranslation('sources')
  const say = useSay()
  if (step.ok) {
    return (
      <div
        className={cn(
          'grid gap-1 rounded-md px-3 py-2.5 text-sm leading-snug',
          stale ? 'bg-subtle text-fg-muted' : 'bg-success-soft',
        )}
      >
        <p className="flex items-start gap-2 font-semibold text-success-text">
          <CircleCheck aria-hidden className={cn(iconSm, 'mt-0.5')} />
          {stale ? t('connect.stale') : t('connect.ok')}
        </p>
        {step.message ? (
          <p className="pl-5.5 text-fg-muted">
            {say(step.message_code, step.params, step.message)}
          </p>
        ) : null}
      </div>
    )
  }
  return (
    <ProblemNote
      problem={{
        code: step.code ?? 'check_failed',
        message: step.message,
        fix: step.fix,
        message_code: step.message_code,
        fix_code: step.fix_code,
        params: step.params,
      }}
    >
      <span className="text-xs text-fg-muted">{t('connect.correct')}</span>
    </ProblemNote>
  )
}

// --- Choose: what to import ------------------------------------------------------

export function ChooseStep({
  connector,
  draft,
  onSaved,
  onBack,
  onDone,
}: {
  connector: Connector
  draft: Connection
  onSaved: (connection: Connection) => void
  onBack: () => void
  onDone: () => void
}) {
  const { t, i18n } = useTranslation('sources')
  const queryClient = useQueryClient()
  const source = useConnectorName()(connector.key, connector.name)
  const field = connector.discovery_field!
  const discovery = useQuery({
    queryKey: [...sourceKeys.one(draft.id), 'discover'],
    queryFn: () => discoverConnection(draft.id),
    staleTime: 0,
    gcTime: 0,
    retry: false,
  })
  const saved = useMemo(() => {
    const value = draft.config[field]
    return Array.isArray(value) ? value.map(String) : []
  }, [draft.config, field])
  const [picked, setPicked] = useState<Set<string> | null>(null)
  const [query, setQuery] = useState('')
  const [manual, setManual] = useState<FormValues>({ [field]: saved })
  const resources = discovery.data?.ok ? discovery.data.resources : []
  const selected =
    picked ??
    new Set([...saved, ...resources.filter((resource) => resource.selected).map((r) => r.id)])
  const manualMode = discovery.isSuccess && resources.length === 0
  const fieldSpec = useMemo(
    () => fieldsOf(connector.config_schema).filter((spec) => spec.path === field),
    [connector, field],
  )

  const save = useMutation({
    mutationFn: (ids: string[]) =>
      updateConnection(draft.id, { config: { ...draft.config, [field]: ids } }),
    onSuccess: (connection) => {
      storeConnection(queryClient, connection)
      onSaved(connection)
      onDone()
    },
  })

  const needle = query.trim().toLowerCase()
  const visible = resources.filter((resource) =>
    `${resource.name} ${resource.id} ${resource.description ?? ''}`.toLowerCase().includes(needle),
  )
  const toggle = (id: string, on: boolean) => {
    const next = new Set(selected)
    if (on) next.add(id)
    else next.delete(id)
    setPicked(next)
  }
  const ids = manualMode
    ? ((toPayload(fieldSpec, manual)[field] as string[] | undefined) ?? [])
    : [...selected]

  const submit = (event: FormEvent) => {
    event.preventDefault()
    if (ids.length) save.mutate(ids)
  }

  return (
    <StepFrame
      title={t('choose.title')}
      lead={t('choose.lead', { source })}
      onSubmit={submit}
      footer={
        <>
          <Button type="submit" variant="primary" loading={save.isPending} disabled={!ids.length}>
            {t('setup.continue')}
          </Button>
          <Button variant="ghost" onClick={onBack}>
            <ArrowLeft aria-hidden />
            {t('setup.back')}
          </Button>
          <span className="text-sm text-fg-subtle tabular-nums" aria-live="polite">
            {ids.length
              ? t('choose.selected', {
                  count: ids.length,
                  formatted: formatNumber(ids.length, i18n.language),
                })
              : t('choose.pickOne')}
          </span>
        </>
      }
    >
      {discovery.isPending ? (
        <div aria-busy className="grid gap-3 rounded-md border border-border p-4">
          <span className="text-sm text-fg-subtle">{t('choose.looking')}</span>
          {[0, 1, 2, 3].map((index) => (
            <div key={index} className="flex items-center gap-3">
              <Skeleton className="size-4 rounded-xs" />
              <Skeleton className={index % 2 ? 'w-1/3' : 'w-1/2'} />
            </div>
          ))}
        </div>
      ) : discovery.isError || (discovery.data && !discovery.data.ok) ? (
        <div className="grid gap-4">
          {discovery.data && !discovery.data.ok ? (
            <ProblemNote
              problem={{
                code: discovery.data.code ?? 'source_error',
                message: discovery.data.message,
                fix: discovery.data.fix,
                message_code: discovery.data.message_code,
                fix_code: discovery.data.fix_code,
                params: discovery.data.params,
              }}
            />
          ) : (
            <FormAlert>{errorMessage(discovery.error)}</FormAlert>
          )}
          <div>
            <Button onClick={() => void discovery.refetch()}>
              <RefreshCw aria-hidden />
              {t('choose.retry')}
            </Button>
          </div>
          <ManualPick
            connector={connector}
            fields={fieldSpec}
            values={manual}
            onChange={setManual}
          />
        </div>
      ) : manualMode ? (
        <div className="grid gap-4">
          <p className="text-sm text-fg-muted">{t('choose.nothing')}</p>
          <ManualPick
            connector={connector}
            fields={fieldSpec}
            values={manual}
            onChange={setManual}
          />
        </div>
      ) : (
        <div className="grid gap-3">
          <div className="flex flex-wrap items-center gap-2">
            {resources.length > 6 ? (
              <SearchField
                label={t('choose.search')}
                placeholder={t('choose.search')}
                value={query}
                onValueChange={setQuery}
                className="w-full sm:w-72"
                onKeyDown={(event) => {
                  if (event.key === 'Enter') event.preventDefault()
                }}
              />
            ) : null}
            <div className="flex gap-1 sm:ml-auto">
              <Button
                size="sm"
                variant="ghost"
                onClick={() => setPicked(new Set([...selected, ...visible.map((item) => item.id)]))}
              >
                {needle ? t('choose.allShown') : t('choose.all')}
              </Button>
              <Button
                size="sm"
                variant="ghost"
                onClick={() => {
                  const next = new Set(selected)
                  for (const item of visible) next.delete(item.id)
                  setPicked(next)
                }}
              >
                {t('choose.none')}
              </Button>
            </div>
          </div>
          <p className="text-xs text-fg-subtle">
            {t('choose.found', {
              count: resources.length,
              formatted: formatNumber(resources.length, i18n.language),
            })}
          </p>
          <ul
            aria-label={t('choose.title')}
            className="max-h-[min(28rem,60vh)] overflow-y-auto rounded-md border border-border"
          >
            {visible.map((resource) => (
              <li
                key={resource.id}
                className="flex items-start gap-3 border-b border-border px-3 py-2.5 last:border-b-0 has-data-[state=checked]:bg-secondary-soft/50"
              >
                <Checkbox
                  className="mt-0.5"
                  checked={selected.has(resource.id)}
                  onCheckedChange={(checked) => toggle(resource.id, checked === true)}
                  aria-label={resource.name}
                  id={`pick-${resource.id}`}
                />
                <label
                  htmlFor={`pick-${resource.id}`}
                  className="grid min-w-0 flex-1 cursor-pointer gap-0.5"
                >
                  <span className="truncate text-sm font-medium text-fg">{resource.name}</span>
                  {resource.description ? (
                    <span className="truncate text-xs text-fg-subtle">{resource.description}</span>
                  ) : null}
                </label>
                {resource.url ? (
                  <a
                    href={resource.url}
                    target="_blank"
                    rel="noreferrer"
                    aria-label={t('choose.openIn', { name: resource.name })}
                    className="mt-0.5 text-fg-subtle hover:text-fg"
                  >
                    <ExternalLink aria-hidden className={iconSm} />
                  </a>
                ) : null}
              </li>
            ))}
            {visible.length === 0 ? (
              <li className="px-3 py-6 text-center text-sm text-fg-subtle">
                {t('catalogue.noMatch', { query })}
              </li>
            ) : null}
          </ul>
        </div>
      )}
      {save.isError ? <FormAlert>{errorMessage(save.error)}</FormAlert> : null}
    </StepFrame>
  )
}

function ManualPick({
  connector,
  fields,
  values,
  onChange,
}: {
  connector: Connector
  fields: FieldSpec[]
  values: FormValues
  onChange: (values: FormValues) => void
}) {
  return (
    <SchemaForm
      connector={connector.key}
      scope={{ kind: 'config' }}
      fields={fields.map((field) => ({ ...field, required: true }))}
      values={values}
      onChange={onChange}
    />
  )
}

// --- Review: how much, who reads it, then start ------------------------------------

export const INTERVALS = [15, 30, 60, 180, 360, 720, 1440]

export function IntervalSelect({
  value,
  onChange,
  disabled,
}: {
  value: number
  onChange: (minutes: number) => void
  disabled?: boolean
}) {
  const { t } = useTranslation('sources')
  const options = INTERVALS.includes(value)
    ? INTERVALS
    : [...INTERVALS, value].sort((a, b) => a - b)
  return (
    <FormField label={t('interval.label')} help={t('interval.help')}>
      <Select
        value={String(value)}
        disabled={disabled}
        onChange={(event) => onChange(Number(event.target.value))}
        className="sm:w-72"
      >
        {options.map((minutes) => (
          <option key={minutes} value={minutes}>
            {minutes < 60
              ? t('interval.minutes', { count: minutes })
              : minutes < 1440
                ? t('interval.hours', { count: minutes / 60 })
                : t('interval.days', { count: minutes / 1440 })}
          </option>
        ))}
      </Select>
    </FormField>
  )
}

export function ReviewStep({
  workspace,
  connector,
  draft,
  projects,
  levels,
  onBack,
  onEdit,
  onActivated,
}: {
  workspace: Workspace
  connector: Connector
  draft: Connection
  projects: Project[]
  levels: Level[]
  onBack: () => void
  onEdit: (step: StepId) => void
  onActivated: () => void
}) {
  const { t, i18n } = useTranslation('sources')
  const queryClient = useQueryClient()
  const invalidate = useInvalidateConnections()
  const pull = hasCapability(connector, 'pull')
  const estimate = useQuery({
    queryKey: [...sourceKeys.one(draft.id), 'estimate', draft.updated_at],
    queryFn: () => estimateConnection(draft.id),
    enabled: pull,
    retry: false,
  })
  // An instance source without a default project has no audience yet: its rules give one.
  const fallback = draft.project_id === null
  const audience = useAudience(draft.id, undefined, !fallback)
  const field = connector.discovery_field
  const chosen =
    field && Array.isArray(draft.config[field]) ? (draft.config[field] as unknown[]) : []
  const name = useConnectorName()(connector.key, connector.name)

  const interval = useMutation({
    mutationFn: (minutes: number) => updateConnection(draft.id, { sync_interval_minutes: minutes }),
    onSuccess: (connection) => storeConnection(queryClient, connection),
  })
  const activate = useMutation({
    mutationFn: () => connectionCall(draft.id, 'activate'),
    onSuccess: (connection) => {
      storeConnection(queryClient, connection)
      void invalidate(connection.workspace_id)
      onActivated()
    },
  })

  const number = (value: number) => formatNumber(value, i18n.language)
  let size: string
  if (!pull) size = t('review.pushOnly', { source: name })
  else if (estimate.isPending) size = ''
  else if (estimate.isError || !estimate.data?.ok) size = t('review.estimateFailed')
  else if (estimate.data.items === null) size = t('review.unknownSize')
  else
    size = t('review.size', {
      count: estimate.data.items,
      formatted: number(estimate.data.items),
      minutes: t('review.minutes', { count: estimate.data.minutes ?? 1 }),
    })

  return (
    <StepFrame
      title={t('review.title')}
      lead={t('review.lead')}
      onSubmit={(event) => {
        event.preventDefault()
        activate.mutate()
      }}
      footer={
        <>
          <Button type="submit" variant="primary" loading={activate.isPending}>
            {t('review.start')}
          </Button>
          <Button variant="ghost" onClick={onBack}>
            <ArrowLeft aria-hidden />
            {t('setup.back')}
          </Button>
        </>
      }
    >
      <dl className="grid border-t border-border text-sm">
        <ReviewRow
          label={t('review.what')}
          onEdit={() => onEdit(field && chosen.length ? 'choose' : 'connect')}
        >
          {field && chosen.length
            ? t('review.chosen', { count: chosen.length, formatted: number(chosen.length) })
            : name}
        </ReviewRow>
        <ReviewRow label={t('review.where')} onEdit={() => onEdit('basics')}>
          {fallback ? (
            t('review.toSort', { workspace: workspace.name })
          ) : (
            <TargetLine connection={draft} projects={projects} levels={levels} />
          )}
        </ReviewRow>
        <ReviewRow label={t('review.how')}>
          {estimate.isPending && pull ? (
            <Skeleton className="w-2/3" />
          ) : (
            <span>
              {size}
              {estimate.data?.note ? (
                <span className="text-fg-subtle"> {estimate.data.note}</span>
              ) : null}
            </span>
          )}
        </ReviewRow>
      </dl>

      <section aria-labelledby="review-audience" className="grid gap-3">
        <h3 id="review-audience" className="text-sm font-semibold">
          {t('review.audience')}
        </h3>
        {fallback ? (
          <p className="max-w-(--measure) text-sm text-fg-muted">{t('review.fallback')}</p>
        ) : audience.isError ? (
          <FormAlert>{errorMessage(audience.error)}</FormAlert>
        ) : (
          <AudiencePanel audience={audience.data} levels={levels} workspace={workspace} />
        )}
      </section>

      {pull ? (
        <IntervalSelect
          value={interval.variables ?? draft.sync_interval_minutes}
          onChange={(minutes) => interval.mutate(minutes)}
        />
      ) : null}

      {activate.isError ? (
        <FormAlert>
          {errorMessage(activate.error)}{' '}
          <button
            type="button"
            className="cursor-pointer font-semibold underline underline-offset-2"
            onClick={() => onEdit('connect')}
          >
            {t('review.fix')}
          </button>
        </FormAlert>
      ) : null}
    </StepFrame>
  )
}

function ReviewRow({
  label,
  children,
  onEdit,
}: {
  label: string
  children: ReactNode
  onEdit?: () => void
}) {
  const { t } = useTranslation('sources')
  return (
    <div className="grid gap-1 border-b border-border py-3 sm:grid-cols-[9rem_minmax(0,1fr)_auto] sm:items-center sm:gap-4">
      <dt className="text-xs font-semibold text-fg-subtle">{label}</dt>
      <dd className="min-w-0 text-fg">{children}</dd>
      {onEdit ? (
        <button
          type="button"
          onClick={onEdit}
          aria-label={t('review.change', { what: label })}
          className="cursor-pointer justify-self-start rounded-xs text-sm font-semibold text-secondary-text underline-offset-2 hover:underline focus-visible:shadow-focus focus-visible:outline-none sm:justify-self-end"
        >
          {t('review.changeShort')}
        </button>
      ) : null}
    </div>
  )
}

// --- Done: the first import starting ---------------------------------------------

export function DoneStep({
  workspace,
  connector,
  connectionId,
}: {
  workspace: Workspace
  connector: Connector
  connectionId: string
}) {
  const { t, i18n } = useTranslation('sources')
  const connection = useConnection(connectionId).data
  const projects = useProjects(workspace.id).data ?? []
  const name = useConnectorName()(connector.key, connector.name)
  const heading = useRef<HTMLHeadingElement>(null)
  useEffect(() => heading.current?.focus(), [])
  if (!connection) return null
  const pull = hasCapability(connector, 'pull')
  return (
    <div className="grid gap-8">
      <div className="grid gap-3">
        <h2
          ref={heading}
          tabIndex={-1}
          className="flex items-center gap-2.5 font-display text-2xl font-semibold tracking-heading outline-none"
        >
          <PartyPopper aria-hidden className="size-6 stroke-[1.5] text-secondary" />
          {t('done.title', { source: connection.name })}
        </h2>
        <p className="max-w-(--measure) text-fg-muted">
          {pull ? t('done.pull') : t('done.push', { source: name })}
        </p>
        <div
          aria-live="polite"
          className="flex flex-wrap items-center gap-x-4 gap-y-2 border-y border-border py-3 text-sm"
        >
          <HealthLabel connection={connection} />
          <span className="text-fg-muted tabular-nums">
            {t('meta.items', {
              count: connection.health.item_count,
              formatted: formatNumber(connection.health.item_count, i18n.language),
            })}
          </span>
          {connection.health.problem ? (
            <ProblemNote problem={connection.health.problem} className="w-full" />
          ) : null}
        </div>
      </div>
      {hasCapability(connector, 'webhook') ? (
        <WebhookHelper
          connection={connection}
          connector={connector}
          heading={pull ? t('webhook.titleOptional') : t('webhook.title')}
        />
      ) : null}
      {connector.key === CAPTURE_CONNECTOR ? (
        <CaptureAddressSection connection={connection} />
      ) : null}
      <div className="flex flex-wrap gap-2 border-t border-border pt-5">
        <Button asChild variant="primary">
          <Link to={connectionPath(workspace.slug, connection, projects)}>{t('done.open')}</Link>
        </Button>
        <Button asChild variant="ghost">
          {/* Back to the Sources tab of the project it now feeds. */}
          <Link
            to={sourcePaths.list(
              workspace.slug,
              projects.find((project) => project.id === connection.project_id)?.slug,
            )}
          >
            {t('done.back')}
          </Link>
        </Button>
      </div>
    </div>
  )
}
