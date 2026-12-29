import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import type { FormEvent } from 'react'
import { useTranslation } from 'react-i18next'
import { api, unwrap } from '@/api/client'
import type { Schemas } from '@/api/client'
import { errorMessage } from '@/api/errors'
import { isAdminRole } from '@/api/hooks'
import { FormAlert } from '@/components/FormAlert'
import { PasswordInput } from '@/components/PasswordInput'
import { Button } from '@/components/ui/Button'
import { Checkbox } from '@/components/ui/Checkbox'
import {
  Dialog,
  DialogBody,
  DialogClose,
  DialogContent,
  DialogFooter,
  DialogHeader,
} from '@/components/ui/Dialog'
import { FormField } from '@/components/ui/FormField'
import { Input, Select } from '@/components/ui/Input'
import { useCurrentWorkspace } from '@/features/shell/WorkspaceContext'
import { settingsKeys, useModels, useWorkspaceRules } from '../../api'
import type { ModelSlot } from '../../api'
import { useSaveLine } from '../../lines/context'
import { Choices, Help } from '../../lines/controls'
import { Line } from '../../lines/Line'
import { useLineName } from '../../lines/names'
import type { LineId } from '../../lines/registry'
import { testProblem } from '../../models'
import { LineFailed, touch, useAccessTo } from '../pieces'

type Slot = ModelSlot['slot']
type Provider = Schemas['ModelSlotUpdate']['provider']

const SLOTS = {
  'ws.modelAnswers': 'chat',
  'ws.modelJobs': 'fast',
  'ws.modelSearch': 'embedding',
} as const satisfies Partial<Record<LineId, Slot>>

export type ModelLineId = keyof typeof SLOTS

export function ModelLine({ id }: { id: ModelLineId }) {
  const access = useAccessTo(id)
  if (access === 'hidden') return null
  return access === 'edit' ? <ModelToChange id={id} /> : <ModelToRead id={id} />
}

function useModelValue() {
  const { t } = useTranslation('settings')
  const personal = useCurrentWorkspace().kind === 'personal'
  return (slot: Pick<ModelSlot, 'model' | 'source' | 'configured'>) => {
    if (!slot.model || !slot.source) return t('wsAi.model.none')
    const model = slot.configured ? slot.model : t('wsAi.model.noKey', { model: slot.model })
    if (slot.source === 'instance') return t('wsAi.model.server', { model })
    return t(personal ? 'wsAi.model.ownPersonal' : 'wsAi.model.own', { model })
  }
}

function ModelToRead({ id }: { id: ModelLineId }) {
  const rules = useWorkspaceRules(useCurrentWorkspace().id)
  const valueOf = useModelValue()
  const { t } = useTranslation('settings')
  if (rules.isError) return <LineFailed id={id} query={rules} />
  const model = rules.data?.models.find((item) => item.slot === SLOTS[id])
  return (
    <Line
      id={id}
      value={rules.data ? (model ? valueOf(model) : t('wsAi.model.none')) : undefined}
    />
  )
}

function ModelToChange({ id }: { id: ModelLineId }) {
  const models = useModels(useCurrentWorkspace().id)
  const valueOf = useModelValue()
  if (models.isError) return <LineFailed id={id} query={models} />
  const slot = models.data?.find((item) => item.slot === SLOTS[id])
  return (
    <Line id={id} value={slot && valueOf(slot)}>
      {slot ? <ModelBody id={id} slot={slot} /> : null}
    </Line>
  )
}

function ModelBody({ id, slot }: { id: ModelLineId; slot: ModelSlot }) {
  const { t } = useTranslation('settings')
  const workspace = useCurrentWorkspace()
  const queryClient = useQueryClient()
  const { save, saving } = useSaveLine(id)
  const [editing, setEditing] = useState(false)
  const path = { workspace_id: workspace.id, slot: slot.slot }
  const test = useMutation({
    mutationFn: () =>
      unwrap(
        api.POST('/api/v1/workspaces/{workspace_id}/models/{slot}/test', { params: { path } }),
      ),
  })
  const own = slot.source === 'workspace'
  const choices = slot.choices ?? []
  // Who only looks after AI and costs chooses among the models an admin set up.
  const admin = isAdminRole(workspace.role)
  const label = useLineName()(id)
  const choose = (model: Schemas['ModelChoice']) =>
    save(
      async () => {
        const updated = await unwrap(
          api.PUT('/api/v1/workspaces/{workspace_id}/models/{slot}', {
            params: { path },
            body: model,
          }),
        )
        test.reset()
        queryClient.setQueryData(settingsKeys.models(workspace.id), updated)
      },
      { keepOpen: true },
    )
  const back = async () => {
    const updated = await unwrap(
      api.DELETE('/api/v1/workspaces/{workspace_id}/models/{slot}', { params: { path } }),
    )
    test.reset()
    queryClient.setQueryData(settingsKeys.models(workspace.id), updated)
  }

  return (
    <div className="grid gap-3">
      <Help>{t(`wsAi.model.does.${slot.slot}`)}</Help>
      {slot.configured ? null : <Help>{t(`models.missing.${slot.slot}`)}</Help>}
      {admin ? null : (
        <>
          {choices.length > 1 ? (
            <Choices
              label={label}
              value={String(
                choices.findIndex(
                  (one) => one.model === slot.model && one.base_url === slot.base_url,
                ),
              )}
              disabled={saving}
              onChoose={(index) => void choose(choices[Number(index)]!)}
              options={choices.map((one, index) => ({
                value: String(index),
                label: one.model,
                hint: one.base_url ?? undefined,
              }))}
            />
          ) : null}
          <Help>{t('wsAi.model.approved')}</Help>
        </>
      )}
      <div className="flex flex-wrap items-center gap-2">
        {admin ? (
          <Button className={touch} onClick={() => setEditing(true)}>
            {t(
              own
                ? 'wsAi.model.edit'
                : workspace.kind === 'personal'
                  ? 'wsAi.model.usePersonal'
                  : 'wsAi.model.use',
            )}
          </Button>
        ) : null}
        {slot.source ? (
          <Button className={touch} loading={test.isPending} onClick={() => test.mutate()}>
            {t('wsAi.model.test')}
          </Button>
        ) : null}
        {own && (admin || !slot.has_workspace_key) ? (
          <Button
            variant="ghost"
            className={touch}
            loading={saving}
            onClick={() => void save(back, { keepOpen: true })}
          >
            {t('wsAi.model.back')}
          </Button>
        ) : null}
      </div>
      {test.isError ? <FormAlert>{errorMessage(test.error)}</FormAlert> : null}
      {test.data ? <TestResult result={test.data} slot={slot.slot} /> : null}
      <Dialog open={editing} onOpenChange={setEditing}>
        <DialogContent>
          {editing ? (
            <ModelForm
              id={id}
              slot={slot}
              onSaved={() => {
                test.reset()
                setEditing(false)
                // The change is made: the line only has to say so.
                void save(() => Promise.resolve(), { keepOpen: true })
              }}
            />
          ) : null}
        </DialogContent>
      </Dialog>
    </div>
  )
}

function TestResult({ result, slot }: { result: Schemas['ModelTestResult']; slot: Slot }) {
  const { t } = useTranslation('settings')
  if (result.ok)
    return (
      <p role="status" className="text-sm font-semibold text-secondary-text">
        {t('wsAi.model.works', { ms: result.latency_ms ?? 0 })}
      </p>
    )
  return (
    <div role="alert" className="grid max-w-(--measure) gap-1 text-sm text-danger-text">
      <p className="font-semibold">
        {t(`models.problem.${testProblem(result.error)}`, { slot: t(`models.slot.${slot}`) })}
      </p>
      {result.error ? (
        <p className="wrap-anywhere">
          {t('models.providerSaid')} <span className="font-mono text-xs">{result.error}</span>
        </p>
      ) : null}
    </div>
  )
}

function ModelForm({
  id,
  slot,
  onSaved,
}: {
  id: ModelLineId
  slot: ModelSlot
  onSaved: () => void
}) {
  const { t } = useTranslation('settings')
  const title = useLineName()(id)
  const workspace = useCurrentWorkspace()
  const queryClient = useQueryClient()
  const embedding = slot.slot === 'embedding'
  const [provider, setProvider] = useState<Provider>(
    embedding ? 'openai_compatible' : (slot.provider ?? 'anthropic'),
  )
  const [model, setModel] = useState(slot.model ?? '')
  const [address, setAddress] = useState(slot.base_url ?? '')
  const [key, setKey] = useState('')
  // Saving replaces the slot whole: whether the model accepts tools is always sent back.
  const [tools, setTools] = useState(slot.provider === 'openai_compatible' && slot.tools)
  const [checked, setChecked] = useState(false)
  const url = address.trim()
  const modelError = model.trim() ? undefined : t('wsAi.model.nameRequired')
  // Plain http is for the hosts the operator allows: the server knows them, and says so.
  const urlError = url && !/^https?:\/\//.test(url) ? t('wsAi.model.addressHttps') : undefined

  const submit = useMutation({
    mutationFn: () =>
      unwrap(
        api.PUT('/api/v1/workspaces/{workspace_id}/models/{slot}', {
          params: { path: { workspace_id: workspace.id, slot: slot.slot } },
          body: {
            provider,
            model: model.trim(),
            base_url: url || null,
            api_key: key || undefined,
            tools: provider === 'openai_compatible' && tools,
          },
        }),
      ),
    onSuccess: (updated) => {
      queryClient.setQueryData(settingsKeys.models(workspace.id), updated)
      onSaved()
    },
  })

  function onSubmit(event: FormEvent) {
    event.preventDefault()
    setChecked(true)
    if (!modelError && !urlError && !submit.isPending) submit.mutate()
  }

  return (
    <form onSubmit={onSubmit} noValidate className="flex max-h-[calc(var(--screen)-2rem)] flex-col">
      <DialogHeader title={title} />
      <DialogBody className="min-h-0 space-y-4 overflow-y-auto">
        {submit.isError ? <FormAlert>{errorMessage(submit.error)}</FormAlert> : null}
        {embedding ? null : (
          <FormField label={t('wsAi.model.provider')}>
            <Select
              className="phone:[&>select]:h-11"
              value={provider}
              onChange={(event) => setProvider(event.target.value as Provider)}
            >
              <option value="anthropic">{t('wsAi.model.anthropic')}</option>
              <option value="openai_compatible">{t('wsAi.model.openai')}</option>
            </Select>
          </FormField>
        )}
        <FormField label={t('wsAi.model.name')} error={checked ? modelError : undefined}>
          <Input
            className={touch}
            autoFocus
            value={model}
            maxLength={128}
            autoComplete="off"
            spellCheck={false}
            placeholder={t(`models.modelPlaceholder.${slot.slot}`)}
            onChange={(event) => setModel(event.target.value)}
          />
        </FormField>
        <FormField label={t('wsAi.model.address')} error={checked ? urlError : undefined}>
          <Input
            className={touch}
            type="url"
            value={address}
            maxLength={500}
            autoComplete="off"
            spellCheck={false}
            placeholder={t('wsAi.model.addressHelp')}
            onChange={(event) => setAddress(event.target.value)}
          />
        </FormField>
        <FormField label={t('wsAi.model.key')} help={t('wsAi.model.keyHelp')}>
          <PasswordInput
            value={key}
            autoComplete="new-password"
            placeholder={t(slot.has_workspace_key ? 'wsAi.model.keyKept' : 'wsAi.model.keyEmpty')}
            onChange={(event) => setKey(event.target.value)}
          />
        </FormField>
        {slot.slot === 'chat' && provider === 'openai_compatible' ? (
          <Checkbox
            label={t('wsAi.model.tools')}
            checked={tools}
            onCheckedChange={(on) => setTools(on === true)}
          />
        ) : null}
      </DialogBody>
      <DialogFooter>
        <DialogClose asChild>
          <Button className={touch}>{t('page.cancel')}</Button>
        </DialogClose>
        <Button type="submit" variant="primary" loading={submit.isPending} className={touch}>
          {t('page.save')}
        </Button>
      </DialogFooter>
    </form>
  )
}
