import { Check, Lock, SearchX } from 'lucide-react'
import { useEffect, useMemo, useState } from 'react'
import type { FormEvent, ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, Navigate, useParams, useSearchParams } from 'react-router'
import {
  hasCapability as hasInstanceCapability,
  isAdminRole,
  useInstance,
  useLevels,
  useMe,
  useProjects,
} from '@/api/hooks'
import type { Level, Project, Workspace } from '@/api/hooks'
import { ChoiceList } from '@/components/ChoiceList'
import { LoadError } from '@/components/LoadError'
import { Button } from '@/components/ui/Button'
import { EmptyState } from '@/components/ui/EmptyState'
import { FormField } from '@/components/ui/FormField'
import { Input } from '@/components/ui/Input'
import { Skeleton } from '@/components/ui/Skeleton'
import { WhoMay } from '@/features/settings/WhoMay'
import { useCurrentWorkspace, usePageTitle } from '@/features/shell/WorkspaceContext'
import { cn } from '@/lib/cn'
import { hasCapability, useConnection, useConnectors } from './api'
import type { Connection, ConnectionScope, Connector } from './api'
import { creatableScopes, targetProjects } from './access'
import { guideOf } from './connectors'
import {
  ConnectorGlyph,
  SourcesFrame,
  gutter,
  useConnectorDescription,
  useConnectorName,
} from './parts'
import { sourcePaths } from './paths'
import { connectionPath, useSourceProject, useSourcesCrumbs } from './scope'
import { initialValues, fieldsOf } from './formModel'
import type { FormValues } from './formModel'
import { ChooseStep, ConnectStep, DoneStep, ReviewStep } from './SetupSteps'
import { clearSetup, readSetup, setupKey, writeSetup } from './storage'
import { TargetFields, assignableLevels, defaultLevel } from './target'
import type { Target } from './target'

export type StepId = 'basics' | 'connect' | 'choose' | 'review' | 'done'

export interface Basics {
  name: string
  scope: ConnectionScope
  target: Target
}

interface Stored {
  basics: Basics
  config: FormValues
  step: StepId
}

/** The steps of a connector, in order. "Choose" only when it can list what to import. */
export function stepsOf(connector: Connector): StepId[] {
  return hasCapability(connector, 'discovery') && connector.discovery_field
    ? ['basics', 'connect', 'choose', 'review']
    : ['basics', 'connect', 'review']
}

/** The guided setup of a connection, from the catalogue or resumed from a draft. */
export function SetupPage() {
  const { t } = useTranslation('sources')
  const { connector: key = '' } = useParams()
  const [search] = useSearchParams()
  const draftId = search.get('draft') ?? undefined
  const workspace = useCurrentWorkspace()
  const instanceAdmin = Boolean(useMe().data?.user.is_instance_admin)
  const connectors = useConnectors()
  const connector = connectors.data?.find((item) => item.key === key)
  const draft = useConnection(draftId)
  const projects = useProjects(workspace.id)
  const levels = useLevels(workspace.id)
  const name = useConnectorName()(key, connector?.name)
  // Opened from a project: it is the destination chosen to start with.
  const place = useSourceProject()
  // The draft as it was when this setup opened: it decides where to start.
  const [opened] = useState(() => draftId)
  usePageTitle(
    ...useSourcesCrumbs(),
    { label: t('catalogue.title'), href: sourcePaths.catalogue(workspace.slug, place?.slug) },
    connector ? name : t('setup.title'),
  )

  if (creatableScopes(workspace).length === 0) {
    return (
      <SourcesFrame title={t('setup.title')}>
        <div className={gutter}>
          <EmptyState
            icon={Lock}
            titleAs="h2"
            title={t('catalogue.noAccessTitle')}
            description={
              <WhoMay workspace={workspace} action="personal_sources" className="text-fg-muted" />
            }
          />
        </div>
      </SourcesFrame>
    )
  }
  const failed = [connectors, projects, levels].find((query) => query.isError)
  if (failed || (opened && draft.isError)) {
    const error = failed?.error ?? draft.error
    return (
      <SourcesFrame title={t('setup.title')}>
        <div className={gutter}>
          <LoadError
            error={error}
            onRetry={() => void (failed ?? draft).refetch()}
            className="p-0 sm:p-0"
          />
        </div>
      </SourcesFrame>
    )
  }
  if (
    connectors.isPending ||
    projects.isPending ||
    levels.isPending ||
    (opened && draft.isPending)
  ) {
    return <SetupLoading />
  }
  if (!connector) {
    return (
      <SourcesFrame title={t('setup.title')}>
        <div className={gutter}>
          <EmptyState
            icon={SearchX}
            titleAs="h2"
            title={t('setup.unknownTitle')}
            description={t('setup.unknownBody', { key })}
            actions={
              <Button asChild variant="primary">
                <Link to={sourcePaths.catalogue(workspace.slug, place?.slug)}>
                  {t('setup.backToCatalogue')}
                </Link>
              </Button>
            }
          />
        </div>
      </SourcesFrame>
    )
  }
  // An old link to a setup finished since: the connection itself is more useful.
  if (opened && draft.data && draft.data.state !== 'draft') {
    return <Navigate replace to={connectionPath(workspace.slug, draft.data, projects.data ?? [])} />
  }
  return (
    <Wizard
      workspace={workspace}
      connector={connector}
      initialDraft={opened ? draft.data : undefined}
      projects={targetProjects(projects.data ?? [])}
      levels={assignableLevels(levels.data ?? [], workspace)}
      preferred={place?.id}
      wholeInstance={
        search.get('scope') === 'instance' &&
        instanceAdmin &&
        workspace.kind === 'company' &&
        isAdminRole(workspace.role)
      }
    />
  )
}

function SetupLoading() {
  const { t } = useTranslation()
  return (
    <div aria-busy className={cn(gutter, 'mx-auto w-full max-w-256 pt-4 sm:pt-6')}>
      <span className="sr-only">{t('ui.loading')}</span>
      <div className="flex items-center gap-3">
        <Skeleton className="size-10 rounded-sm" />
        <Skeleton className="h-5 w-48" />
      </div>
      <div className="mt-10 grid gap-5">
        <Skeleton className="w-1/4" />
        <Skeleton className="h-(--control-md) w-full rounded-sm" />
        <Skeleton className="w-1/4" />
        <Skeleton className="h-(--control-md) w-full rounded-sm" />
      </div>
    </div>
  )
}

interface WizardProps {
  workspace: Workspace
  connector: Connector
  initialDraft: Connection | undefined
  projects: Project[]
  levels: Level[]
  /** The project the setup was opened from, when the person may import into it. */
  preferred?: string
  /** Opened from the sources of the instance: a source of the whole instance to start with. */
  wholeInstance?: boolean
}

function initialBasics(
  workspace: Workspace,
  connector: Connector,
  name: string,
  projects: Project[],
  levels: Level[],
  draft: Connection | undefined,
  preferred?: string,
  instance = false,
): Basics {
  if (draft) {
    return {
      name: draft.name,
      scope: draft.scope,
      target: {
        projectId: draft.project_id ?? '',
        levelRank: draft.level_rank ?? 0,
        private: draft.private,
      },
    }
  }
  const project =
    projects.find((item) => item.id === preferred) ??
    projects.find((item) => item.is_default) ??
    projects[0]
  const scope = instance ? 'instance' : (creatableScopes(workspace)[0] ?? 'personal')
  return {
    name,
    scope,
    target: {
      projectId: project?.id ?? '',
      levelRank: defaultLevel(project, levels, guideOf(connector.key)?.sensitive) ?? 0,
      private: scope === 'personal',
    },
  }
}

function Wizard({
  workspace,
  connector,
  initialDraft,
  projects,
  levels,
  preferred,
  wholeInstance,
}: WizardProps) {
  const { t } = useTranslation('sources')
  const [, setSearch] = useSearchParams()
  const connectorName = useConnectorName()(connector.key, connector.name)
  const describe = useConnectorDescription()
  const steps = stepsOf(connector)
  const fields = useMemo(() => fieldsOf(connector.config_schema), [connector])
  const [draftId, setDraftId] = useState(initialDraft?.id)
  const draft = useConnection(draftId).data ?? initialDraft
  const [storageKey, setStorageKey] = useState(() =>
    setupKey(workspace.id, connector.key, initialDraft?.id),
  )
  const [stored] = useState(() => readSetup<Stored>(storageKey))
  const [basics, setBasics] = useState<Basics>(() => {
    const fresh = initialBasics(
      workspace,
      connector,
      connectorName,
      projects,
      levels,
      initialDraft,
      preferred,
      wholeInstance,
    )
    const saved = initialDraft ? undefined : stored?.basics
    if (!saved) return fresh
    if (wholeInstance) return { ...saved, scope: 'instance' }
    // A setup left halfway, started again from another project: that project is the destination.
    return preferred &&
      projects.some((item) => item.id === preferred) &&
      saved.target.projectId !== preferred
      ? { ...saved, target: { ...fresh.target, private: saved.target.private } }
      : saved
  })
  const [config, setConfig] = useState<FormValues>(() =>
    initialValues(fields, initialDraft?.config ?? stored?.config ?? {}),
  )
  // Without Google sign-in on the server, a new connection starts on its own sign-in
  // method, once the server says so: the account in Syna cannot work there, even when a
  // setup left halfway kept it. A saved connection keeps what it holds.
  const instance = useInstance().data
  const [signInChecked, setSignInChecked] = useState(Boolean(initialDraft))
  if (!signInChecked && instance) {
    setSignInChecked(true)
    const field = guideOf(connector.key)?.variantField
    const other = guideOf(connector.key)?.variants.find((variant) => variant !== 'account')
    if (
      field &&
      other &&
      !hasInstanceCapability(instance, 'google_sign_in') &&
      config[field] === 'account'
    )
      setConfig({ ...config, [field]: other })
  }
  const [step, setStep] = useState<StepId>(() => {
    const saved = stored?.step
    if (initialDraft)
      return saved && saved !== 'basics' && steps.includes(saved) ? saved : 'connect'
    return saved === 'connect' ? 'connect' : 'basics'
  })

  useEffect(() => {
    if (step !== 'done') writeSetup<Stored>(storageKey, { basics, config, step })
  }, [storageKey, basics, config, step])

  /** The draft exists from the first save on: the setup now follows it. */
  const adoptDraft = (connection: Connection) => {
    clearSetup(storageKey)
    setDraftId(connection.id)
    setStorageKey(setupKey(workspace.id, connector.key, connection.id))
    setSearch({ draft: connection.id }, { replace: true })
  }

  const finish = () => {
    clearSetup(storageKey)
    setStep('done')
  }

  const index = steps.indexOf(step)
  const next = () => setStep(steps[index + 1] ?? 'done')

  return (
    <SourcesFrame
      className="max-w-256"
      eyebrow={t('setup.eyebrow')}
      title={connectorName}
      lead={describe(connector)}
      leading={<ConnectorGlyph connector={connector.key} size="lg" className="mt-1" />}
    >
      <div className={gutter}>
        <Progress steps={steps} current={step} onGo={setStep} />

        <div
          key={step}
          className="mt-8 transition-[opacity,translate] duration-(--duration-base) ease-out starting:translate-y-1 starting:opacity-0 motion-reduce:transition-none"
        >
          {step === 'basics' ? (
            <BasicsStep
              workspace={workspace}
              connector={connector}
              projects={projects}
              levels={levels}
              value={basics}
              onChange={setBasics}
              draft={draft}
              onDone={next}
            />
          ) : step === 'connect' ? (
            <ConnectStep
              workspace={workspace}
              connector={connector}
              fields={fields}
              basics={basics}
              config={config}
              onConfigChange={setConfig}
              draft={draft}
              onDraft={adoptDraft}
              onBack={() => setStep('basics')}
              onDone={next}
            />
          ) : step === 'choose' && draft ? (
            <ChooseStep
              connector={connector}
              draft={draft}
              onSaved={(saved) => setConfig(initialValues(fields, saved.config))}
              onBack={() => setStep('connect')}
              onDone={next}
            />
          ) : step === 'review' && draft ? (
            <ReviewStep
              workspace={workspace}
              connector={connector}
              draft={draft}
              projects={projects}
              levels={levels}
              onBack={() => setStep(steps[index - 1] ?? 'connect')}
              onEdit={setStep}
              onActivated={finish}
            />
          ) : step === 'done' && draft ? (
            <DoneStep workspace={workspace} connector={connector} connectionId={draft.id} />
          ) : (
            <BasicsStep
              workspace={workspace}
              connector={connector}
              projects={projects}
              levels={levels}
              value={basics}
              onChange={setBasics}
              draft={draft}
              onDone={() => setStep('connect')}
            />
          )}
        </div>
      </div>
    </SourcesFrame>
  )
}

/** Where the setup stands: every step, the current one marked, the done ones reachable. */
function Progress({
  steps,
  current,
  onGo,
}: {
  steps: StepId[]
  current: StepId
  onGo: (step: StepId) => void
}) {
  const { t } = useTranslation('sources')
  const index = current === 'done' ? steps.length : steps.indexOf(current)
  const percent = Math.round((Math.min(index, steps.length) / steps.length) * 100)
  return (
    <nav aria-label={t('setup.progress')}>
      <p className="mb-2 text-xs font-semibold text-fg-subtle sm:hidden">
        {current === 'done'
          ? t('setup.allDone')
          : t('setup.stepOf', {
              step: index + 1,
              total: steps.length,
              name: t(`steps.${current}`),
            })}
      </p>
      <div className="h-0.5 overflow-hidden rounded-full bg-muted sm:hidden">
        <div
          className="h-full bg-secondary transition-[width] duration-(--duration-base) ease-out"
          style={{ width: `${percent}%` }}
        />
      </div>
      <ol className="hidden gap-2 sm:flex">
        {steps.map((step, position) => {
          const done = position < index
          const isCurrent = step === current
          const content = (
            <>
              <span
                aria-hidden
                className={cn(
                  'grid size-5 shrink-0 place-items-center rounded-full text-2xs font-bold tabular-nums transition-colors duration-(--duration-fast) ease-out',
                  done
                    ? 'bg-secondary text-on-secondary'
                    : isCurrent
                      ? 'bg-fg text-fg-inverse'
                      : 'bg-muted text-fg-subtle',
                )}
              >
                {done ? <Check className="size-3 stroke-[2.4]" /> : position + 1}
              </span>
              <span
                className={cn('truncate', isCurrent ? 'font-semibold text-fg' : 'text-fg-muted')}
              >
                {t(`steps.${step}`)}
              </span>
              {done ? <span className="sr-only">{t('setup.stepDone')}</span> : null}
            </>
          )
          return (
            <li
              key={step}
              className={cn(
                'flex min-w-0 flex-1 items-center border-t-2 pt-2 text-sm transition-colors duration-(--duration-base) ease-out',
                done ? 'border-secondary' : isCurrent ? 'border-fg' : 'border-border',
              )}
            >
              {done && current !== 'done' ? (
                <button
                  type="button"
                  onClick={() => onGo(step)}
                  className="flex min-w-0 cursor-pointer items-center gap-2 rounded-xs hover:[&>span:last-of-type]:text-fg"
                >
                  {content}
                </button>
              ) : (
                <span
                  aria-current={isCurrent ? 'step' : undefined}
                  className="flex min-w-0 items-center gap-2"
                >
                  {content}
                </span>
              )}
            </li>
          )
        })}
      </ol>
    </nav>
  )
}

/** The frame every step shares: a short heading, the content, and the buttons. */
export function StepFrame({
  title,
  lead,
  children,
  footer,
  aside,
  onSubmit,
}: {
  title: ReactNode
  lead?: ReactNode
  children: ReactNode
  footer: ReactNode
  aside?: ReactNode
  onSubmit?: (event: FormEvent<HTMLFormElement>) => void
}) {
  const body = (
    <>
      <div className={cn('grid gap-8', aside ? 'lg:grid-cols-[minmax(0,1fr)_18rem]' : undefined)}>
        <div className={cn('grid min-w-0 content-start gap-6', !aside && 'max-w-180')}>
          <div>
            <h2 className="font-display text-xl font-semibold tracking-heading">{title}</h2>
            {lead ? <p className="mt-1 max-w-(--measure) text-fg-muted">{lead}</p> : null}
          </div>
          {children}
        </div>
        {aside ? (
          <div className="order-first lg:sticky lg:top-4 lg:order-none lg:self-start">{aside}</div>
        ) : null}
      </div>
      <div className="mt-8 flex flex-wrap items-center gap-2 border-t border-border pt-5">
        {footer}
      </div>
    </>
  )
  return onSubmit ? (
    <form noValidate onSubmit={onSubmit}>
      {body}
    </form>
  ) : (
    <div>{body}</div>
  )
}

function BasicsStep({
  workspace,
  connector,
  projects,
  levels,
  value,
  onChange,
  draft,
  onDone,
}: {
  workspace: Workspace
  connector: Connector
  projects: Project[]
  levels: Level[]
  value: Basics
  onChange: (value: Basics) => void
  draft: Connection | undefined
  onDone: () => void
}) {
  const { t } = useTranslation('sources')
  const place = useSourceProject()
  const companySpace = workspace.kind === 'company'
  const instanceAdmin = Boolean(useMe().data?.user.is_instance_admin)
  // An instance admin who administers this workspace may make it the fallback of a source
  // for the whole instance.
  const scopes: ConnectionScope[] = [
    ...creatableScopes(workspace),
    ...(instanceAdmin && companySpace && isAdminRole(workspace.role) ? ['instance' as const] : []),
  ]
  const [error, setError] = useState(false)
  const sensitive = guideOf(connector.key)?.sensitive
  const submit = (event: FormEvent) => {
    event.preventDefault()
    if (!value.name.trim()) {
      setError(true)
      return
    }
    onDone()
  }
  return (
    <StepFrame
      title={t('basics.title')}
      lead={t('basics.lead')}
      onSubmit={submit}
      footer={
        <>
          <Button type="submit" variant="primary">
            {t('setup.continue')}
          </Button>
          <Button asChild variant="ghost">
            <Link to={sourcePaths.catalogue(workspace.slug, place?.slug)}>{t('setup.cancel')}</Link>
          </Button>
          {draft ? <span className="text-xs text-fg-subtle">{t('basics.draftNote')}</span> : null}
        </>
      }
    >
      <FormField
        label={t('basics.name')}
        help={t('basics.nameHelp')}
        error={error ? t('form.errors.required') : undefined}
      >
        <Input
          autoFocus
          value={value.name}
          maxLength={120}
          onChange={(event) => {
            setError(false)
            onChange({ ...value, name: event.target.value })
          }}
        />
      </FormField>
      {companySpace && scopes.length > 1 && !draft ? (
        <ChoiceList
          legend={t('basics.scope')}
          value={value.scope}
          onValueChange={(scope) =>
            onChange({
              ...value,
              scope,
              target: { ...value.target, private: scope === 'personal' },
            })
          }
          choices={scopes.map((scope) => ({
            value: scope,
            label: t(`basics.scopes.${scope}`),
            description: t(`basics.scopes.${scope}Help`),
          }))}
        />
      ) : companySpace && !draft ? (
        <p className="text-sm text-fg-muted">{t('basics.personalOnly')}</p>
      ) : null}
      {value.scope === 'instance' ? (
        <p className="max-w-(--measure) text-sm text-fg-muted">
          {t('basics.instanceFallback', { workspace: workspace.name })}
        </p>
      ) : null}
      {value.scope === 'instance' ? null : (
        <TargetFields
          workspace={workspace}
          projects={projects}
          levels={levels}
          value={value.target}
          onChange={(target) => onChange({ ...value, target })}
          canBePrivate={value.scope === 'personal'}
          levelNote={sensitive ? t('basics.sensitive') : undefined}
        />
      )}
    </StepFrame>
  )
}
