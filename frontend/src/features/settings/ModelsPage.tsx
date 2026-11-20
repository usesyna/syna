import { useMutation, useQueryClient } from '@tanstack/react-query'
import { CircleCheck, CircleSlash, TriangleAlert } from 'lucide-react'
import { useState } from 'react'
import type { FormEvent } from 'react'
import { useTranslation } from 'react-i18next'
import { api, unwrap } from '@/api/client'
import type { Schemas } from '@/api/client'
import { errorMessage } from '@/api/errors'
import { useLevels } from '@/api/hooks'
import { FormAlert } from '@/components/FormAlert'
import { levelName } from '@/components/LevelTag'
import { ListLoading } from '@/components/ListLoading'
import { LoadError } from '@/components/LoadError'
import { PasswordInput } from '@/components/PasswordInput'
import { Badge } from '@/components/ui/Badge'
import { Button } from '@/components/ui/Button'
import { Callout } from '@/components/ui/Callout'
import { Switch } from '@/components/ui/Checkbox'
import { FormField } from '@/components/ui/FormField'
import { Input, Select } from '@/components/ui/Input'
import { useCurrentWorkspace } from '@/features/shell/WorkspaceContext'
import { formatList } from '@/lib/format'
import { useToast } from '@/lib/toast'
import { settingsKeys, useModels, useWorkspaceSettings } from './api'
import type { ModelSlot } from './api'
import { testProblem } from './models'
import { SearchIndexSection } from './SearchIndexSection'
import { SettingsPage } from './SettingsPage'
import { UsageSection } from './UsageSection'

type Provider = Schemas['ModelSlotUpdate']['provider']
type Slot = ModelSlot['slot']
type TestResult = Schemas['ModelTestResult']

const UNLIMITED = 2147483647

export function ModelsPage() {
  const { t } = useTranslation('settings')
  const workspace = useCurrentWorkspace()
  const models = useModels(workspace.id)
  const missing = models.data?.filter((slot) => !slot.configured) ?? []

  return (
    <SettingsPage title={t('models.title')} lead={t('models.lead')}>
      <section aria-labelledby="models-title">
        <h2 id="models-title" className="font-display text-xl font-semibold tracking-heading">
          {t('models.slots')}
        </h2>
        <p className="mt-1 max-w-(--measure) text-fg-muted">{t('models.slotsLead')}</p>
        {missing.length > 0 ? (
          <Callout tone="warning" className="mt-4" label={t('models.missingLabel')}>
            {missing.length === 3 ? t('models.noneConfigured') : null}{' '}
            {missing.map((slot) => t(`models.missing.${slot.slot}`)).join(' ')}{' '}
            {t('models.stillWorks')}
          </Callout>
        ) : null}
        <div className="mt-6 grid gap-6">
          {models.isPending ? (
            <ListLoading rows={4} />
          ) : models.isError ? (
            <LoadError error={models.error} onRetry={models.refetch} className="p-0 sm:p-0" />
          ) : (
            models.data.map((slot) => (
              <SlotCard
                // Saving changes the slot: start the form again from what was stored.
                key={`${slot.slot}:${slot.source}:${slot.provider}:${slot.model}:${slot.base_url}:${slot.has_workspace_key}:${slot.tools}`}
                slot={slot}
              />
            ))
          )}
        </div>
      </section>
      {workspace.kind === 'company' ? <CeilingSection /> : null}
      <SearchIndexSection />
      <UsageSection />
    </SettingsPage>
  )
}

function SlotStatus({ slot }: { slot: ModelSlot }) {
  const { t } = useTranslation('settings')
  return (
    <>
      {slot.source ? (
        <Badge tone={slot.source === 'workspace' ? 'info' : 'neutral'}>
          {slot.source === 'workspace' ? t('models.fromWorkspace') : t('models.fromInstance')}
        </Badge>
      ) : null}
      {slot.configured ? null : (
        <Badge tone="warning" icon={<CircleSlash aria-hidden className="size-3" />}>
          {slot.source === 'workspace' ? t('models.needsKey') : t('models.notConfigured')}
        </Badge>
      )}
    </>
  )
}

export function SlotCard({ slot }: { slot: ModelSlot }) {
  const { t } = useTranslation('settings')
  const workspace = useCurrentWorkspace()
  const queryClient = useQueryClient()
  const notify = useToast()
  const embedding = slot.slot === 'embedding'
  const [provider, setProvider] = useState<Provider>(
    embedding ? 'openai_compatible' : (slot.provider ?? 'anthropic'),
  )
  const [baseUrl, setBaseUrl] = useState(slot.base_url ?? '')
  const [model, setModel] = useState(slot.model ?? '')
  const [apiKey, setApiKey] = useState('')
  // Saving replaces the slot whole: whether the model accepts tools is always sent back.
  const [tools, setTools] = useState(slot.provider === 'openai_compatible' && slot.tools)
  const [showErrors, setShowErrors] = useState(false)
  const [result, setResult] = useState<TestResult | null>(null)

  const url = baseUrl.trim()
  const urlError = url && !url.startsWith('https://') ? t('models.urlHttps') : undefined
  const modelError = !model.trim() ? t('models.modelRequired') : undefined
  const dirty =
    provider !== (slot.provider ?? provider) ||
    url !== (slot.base_url ?? '') ||
    model.trim() !== (slot.model ?? '') ||
    apiKey !== '' ||
    (provider === 'openai_compatible' && tools !== slot.tools)

  const refresh = (data: ModelSlot[]) => {
    queryClient.setQueryData(settingsKeys.models(workspace.id), data)
  }

  const save = useMutation({
    mutationFn: () =>
      unwrap(
        api.PUT('/api/v1/workspaces/{workspace_id}/models/{slot}', {
          params: { path: { workspace_id: workspace.id, slot: slot.slot } },
          body: {
            provider,
            model: model.trim(),
            base_url: url || null,
            api_key: apiKey || undefined,
            tools: provider === 'openai_compatible' && tools,
          },
        }),
      ),
    onSuccess: (data) => {
      refresh(data)
      notify({ title: t('models.saved', { slot: t(`models.slot.${slot.slot}`) }) })
    },
  })

  const reset = useMutation({
    mutationFn: () =>
      unwrap(
        api.DELETE('/api/v1/workspaces/{workspace_id}/models/{slot}', {
          params: { path: { workspace_id: workspace.id, slot: slot.slot } },
        }),
      ),
    onSuccess: (data) => {
      refresh(data)
      notify({ title: t('models.resetDone', { slot: t(`models.slot.${slot.slot}`) }) })
    },
  })

  const test = useMutation({
    mutationFn: () =>
      unwrap(
        api.POST('/api/v1/workspaces/{workspace_id}/models/{slot}/test', {
          params: { path: { workspace_id: workspace.id, slot: slot.slot } },
        }),
      ),
    onMutate: () => setResult(null),
    onSuccess: setResult,
  })

  function submit(event: FormEvent) {
    event.preventDefault()
    setShowErrors(true)
    if (urlError || modelError) return
    setResult(null)
    save.mutate()
  }

  const titleId = `slot-${slot.slot}`
  const failure = save.error ?? reset.error ?? test.error

  return (
    <section
      aria-labelledby={titleId}
      className="rounded-lg border border-border bg-surface p-4 sm:p-5"
    >
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
        <h3 id={titleId} className="font-display text-lg font-semibold tracking-heading">
          {t(`models.slot.${slot.slot}`)}
        </h3>
        <SlotStatus slot={slot} />
      </div>
      <p className="mt-1 text-sm text-fg-muted">{t(`models.purpose.${slot.slot}`)}</p>

      <form onSubmit={submit} noValidate className="mt-4 grid gap-4 sm:grid-cols-2">
        {failure ? <FormAlert className="sm:col-span-2">{errorMessage(failure)}</FormAlert> : null}
        <FormField label={t('models.provider')}>
          <Select
            value={provider}
            disabled={embedding}
            onChange={(event) => setProvider(event.target.value as Provider)}
          >
            {embedding ? null : <option value="anthropic">{t('models.anthropic')}</option>}
            <option value="openai_compatible">{t('models.openai')}</option>
          </Select>
        </FormField>
        <FormField label={t('models.model')} error={showErrors ? modelError : undefined}>
          <Input
            value={model}
            maxLength={128}
            autoComplete="off"
            spellCheck={false}
            placeholder={t(`models.modelPlaceholder.${slot.slot}`)}
            onChange={(event) => setModel(event.target.value)}
          />
        </FormField>
        <FormField
          label={t('models.baseUrl')}
          optional
          help={t('models.baseUrlHelp')}
          error={showErrors ? urlError : undefined}
          className="sm:col-span-2"
        >
          <Input
            type="url"
            value={baseUrl}
            maxLength={500}
            autoComplete="off"
            spellCheck={false}
            placeholder="https://"
            onChange={(event) => setBaseUrl(event.target.value)}
          />
        </FormField>
        <FormField
          label={t('models.apiKey')}
          help={slot.has_workspace_key ? t('models.apiKeyKept') : t('models.apiKeyHelp')}
          className="sm:col-span-2"
        >
          <PasswordInput
            value={apiKey}
            autoComplete="new-password"
            placeholder={slot.has_workspace_key ? t('models.apiKeySaved') : ''}
            onChange={(event) => setApiKey(event.target.value)}
          />
        </FormField>
        {slot.slot === 'chat' && provider === 'openai_compatible' ? (
          <div className="grid gap-1 sm:col-span-2">
            <Switch
              label={t('models.tools')}
              checked={tools}
              onCheckedChange={setTools}
              aria-describedby={`${titleId}-tools`}
            />
            <p id={`${titleId}-tools`} className="text-sm text-fg-muted">
              {t('models.toolsHelp')}
            </p>
          </div>
        ) : null}
        <div className="flex flex-wrap items-center gap-2 sm:col-span-2">
          <Button type="submit" variant="primary" loading={save.isPending} disabled={!dirty}>
            {t('models.save')}
          </Button>
          <Button loading={test.isPending} disabled={dirty} onClick={() => test.mutate()}>
            {t('models.test')}
          </Button>
          {slot.source === 'workspace' ? (
            <Button variant="ghost" loading={reset.isPending} onClick={() => reset.mutate()}>
              {t('models.reset')}
            </Button>
          ) : null}
          {dirty ? <span className="text-xs text-fg-subtle">{t('models.saveFirst')}</span> : null}
        </div>
      </form>
      {result ? <TestOutcome result={result} slot={slot.slot} /> : null}
    </section>
  )
}

function TestOutcome({ result, slot }: { result: TestResult; slot: Slot }) {
  const { t } = useTranslation('settings')
  if (result.ok) {
    return (
      <p
        role="status"
        className="mt-4 flex items-start gap-2 rounded-md bg-success-soft px-3 py-2.5 text-sm text-success-text"
      >
        <CircleCheck aria-hidden className="mt-px" />
        {t('models.testOk', { model: result.model ?? '', ms: result.latency_ms ?? 0 })}
      </p>
    )
  }
  const problem = testProblem(result.error)
  return (
    <div
      role="alert"
      className="mt-4 flex items-start gap-2.5 rounded-md bg-danger-soft px-3 py-2.5 text-sm leading-snug text-danger-text"
    >
      <TriangleAlert aria-hidden className="mt-px" />
      <div className="grid gap-1">
        <p className="font-semibold">
          {t(`models.problem.${problem}`, { slot: t(`models.slot.${slot}`) })}
        </p>
        {result.error ? (
          <p>
            {t('models.providerSaid')} <span className="font-mono text-xs">{result.error}</span>
          </p>
        ) : null}
      </div>
    </div>
  )
}

function CeilingSection() {
  const { t } = useTranslation('settings')
  const { t: tCommon } = useTranslation()
  const workspace = useCurrentWorkspace()
  const settings = useWorkspaceSettings(workspace.id)
  const levels = useLevels(workspace.id)

  return (
    <section aria-labelledby="ceiling-title" className="mt-12">
      <h2 id="ceiling-title" className="font-display text-xl font-semibold tracking-heading">
        {t('ceiling.title')}
      </h2>
      <p className="mt-1 max-w-(--measure) text-fg-muted">{t('ceiling.lead')}</p>
      <div className="mt-4">
        {settings.isPending || levels.isPending ? (
          <ListLoading rows={2} />
        ) : settings.isError ? (
          <LoadError error={settings.error} onRetry={settings.refetch} className="p-0 sm:p-0" />
        ) : levels.isError ? (
          <LoadError error={levels.error} onRetry={levels.refetch} className="p-0 sm:p-0" />
        ) : (
          <CeilingForm
            key={String(settings.data.external_processing_max_rank)}
            current={settings.data.external_processing_max_rank ?? null}
            options={levels.data.map((level) => ({
              rank: level.rank,
              name: levelName(level, tCommon),
            }))}
          />
        )}
      </div>
    </section>
  )
}

function CeilingForm({
  current,
  options,
}: {
  current: number | null
  options: { rank: number; name: string }[]
}) {
  const { t, i18n } = useTranslation('settings')
  const workspace = useCurrentWorkspace()
  const queryClient = useQueryClient()
  const notify = useToast()
  const [value, setValue] = useState(current === null ? '' : String(current))
  const mine = workspace.clearance_rank

  const save = useMutation({
    mutationFn: (rank: number | null) =>
      unwrap(
        api.PATCH('/api/v1/workspaces/{workspace_id}/settings', {
          params: { path: { workspace_id: workspace.id } },
          body: { external_processing_max_rank: rank },
        }),
      ),
    onSuccess: (data) => {
      queryClient.setQueryData(settingsKeys.settings(workspace.id), data)
      notify({ title: t('ceiling.saved') })
    },
  })

  const chosen = value === '' ? null : Number(value)
  const above = chosen === null ? [] : options.filter((option) => option.rank > chosen)

  function submit(event: FormEvent) {
    event.preventDefault()
    save.mutate(chosen)
  }

  return (
    <form onSubmit={submit} className="grid max-w-110 gap-4">
      {save.isError ? <FormAlert>{errorMessage(save.error)}</FormAlert> : null}
      <FormField
        label={t('ceiling.label')}
        help={mine < UNLIMITED ? t('ceiling.ownClearance') : undefined}
      >
        <Select value={value} onChange={(event) => setValue(event.target.value)}>
          {/* Removing the limit exposes everything: only someone who sees everything can. */}
          <option value="" disabled={mine < UNLIMITED}>
            {t('ceiling.none')}
          </option>
          {options.map((option) => (
            <option key={option.rank} value={option.rank} disabled={option.rank > mine}>
              {t('ceiling.upTo', { level: option.name })}
            </option>
          ))}
        </Select>
      </FormField>
      <p className="text-sm text-fg-muted">
        {chosen === null
          ? t('ceiling.explainNone')
          : above.length === 0
            ? t('ceiling.explainAll')
            : t('ceiling.explain', {
                levels: formatList(
                  above.map((option) => option.name),
                  i18n.language,
                ),
              })}
      </p>
      <div>
        <Button
          type="submit"
          variant="primary"
          loading={save.isPending}
          disabled={chosen === current}
        >
          {t('ceiling.save')}
        </Button>
      </div>
    </form>
  )
}
