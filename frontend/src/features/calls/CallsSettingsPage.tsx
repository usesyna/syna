import { useMutation, useQueryClient } from '@tanstack/react-query'
import { ShieldCheck } from 'lucide-react'
import { useState } from 'react'
import type { FormEvent } from 'react'
import { useTranslation } from 'react-i18next'
import { ApiError, api, unwrap } from '@/api/client'
import type { Schemas } from '@/api/client'
import { errorMessage } from '@/api/errors'
import { hasCapability, queryKeys, useInstance } from '@/api/hooks'
import { ChoiceList } from '@/components/ChoiceList'
import { FormAlert } from '@/components/FormAlert'
import { Button } from '@/components/ui/Button'
import { FormField } from '@/components/ui/FormField'
import { Input, Select } from '@/components/ui/Input'
import { Skeleton } from '@/components/ui/Skeleton'
import { useWorkspaceDatabases } from '@/features/databases/api'
import { settingsKeys, useWorkspaceSettings } from '@/features/settings/api'
import type { WorkspaceSettings } from '@/features/settings/api'
import { SettingsPage } from '@/features/settings/SettingsPage'
import { useCurrentWorkspace } from '@/features/shell/WorkspaceContext'
import { useToast } from '@/lib/toast'
import { JITSI_TEMPLATE, parseHosts, templateHost, templateProblem, validHost } from './links'
import type { TemplateProblem } from './links'

type Mode = WorkspaceSettings['calls']
const MODES: Mode[] = ['off', 'rooms', 'personal', 'both', 'google_meet']

/** Calls in conversations: how a link comes to exist, and what leaves Syna. For admins. */
export function CallsSettingsPage() {
  const { t } = useTranslation('calls')
  const workspace = useCurrentWorkspace()
  const settings = useWorkspaceSettings(workspace.id)
  return (
    <SettingsPage title={t('settings.title')} lead={t('settings.lead')}>
      {settings.isPending ? (
        <div className="grid max-w-140 gap-3">
          <Skeleton className="w-1/2" />
          <Skeleton className="h-14 rounded-md" />
          <Skeleton className="h-14 rounded-md" />
        </div>
      ) : settings.isError ? (
        <FormAlert>{errorMessage(settings.error)}</FormAlert>
      ) : (
        // A new key starts the form again from what was saved.
        <CallsForm
          key={JSON.stringify([
            settings.data.calls,
            settings.data.call_link_template,
            settings.data.call_link_hosts,
            settings.data.call_database_id,
          ])}
          settings={settings.data}
        />
      )}
    </SettingsPage>
  )
}

function CallsForm({ settings }: { settings: WorkspaceSettings }) {
  const { t } = useTranslation('calls')
  const workspace = useCurrentWorkspace()
  const queryClient = useQueryClient()
  const notify = useToast()
  const [mode, setMode] = useState<Mode>(settings.calls)
  const [template, setTemplate] = useState(settings.call_link_template ?? '')
  const [hosts, setHosts] = useState(settings.call_link_hosts.join(', '))
  const [register, setRegister] = useState(settings.call_database_id ?? '')
  const databases = useWorkspaceDatabases(workspace.id)
  const registers = [...(databases.data ?? [])].sort((a, b) => a.title.localeCompare(b.title))
  const [showErrors, setShowErrors] = useState(false)
  // Google Meet needs Google sign-in on the server; a mode saved before stays shown.
  const google = hasCapability(useInstance().data, 'google_sign_in')
  const modes = MODES.filter(
    (value) => value !== 'google_meet' || google || settings.calls === 'google_meet',
  )

  const rooms = mode === 'rooms' || mode === 'both'
  // Google Meet falls back to the person's own link.
  const personal = mode === 'personal' || mode === 'both' || mode === 'google_meet'
  const trimmed = template.trim()
  const problem: TemplateProblem | 'required' | null = rooms
    ? trimmed
      ? templateProblem(trimmed)
      : 'required'
    : null
  const hostList = parseHosts(hosts)
  const badHost = personal ? hostList.find((host) => !validHost(host)) : undefined
  const host = rooms ? templateHost(trimmed) : null

  const save = useMutation({
    mutationFn: (body: Schemas['WorkspaceSettingsInput']) =>
      unwrap(
        api.PATCH('/api/v1/workspaces/{workspace_id}/settings', {
          params: { path: { workspace_id: workspace.id } },
          body,
        }),
      ),
    onSuccess: async (updated) => {
      queryClient.setQueryData(settingsKeys.settings(workspace.id), updated)
      // The conversation screens learn the mode from the workspace.
      await queryClient.invalidateQueries({ queryKey: queryKeys.me })
      notify({ title: t('settings.saved') })
    },
  })

  const changed =
    mode !== settings.calls ||
    register !== (settings.call_database_id ?? '') ||
    (rooms && trimmed !== (settings.call_link_template ?? '')) ||
    (personal && hostList.join(',') !== settings.call_link_hosts.join(','))

  function submit(event: FormEvent) {
    event.preventDefault()
    setShowErrors(true)
    if (problem || badHost) return
    save.mutate({
      calls: mode,
      call_database_id: register || null,
      ...(rooms ? { call_link_template: trimmed } : {}),
      ...(personal ? { call_link_hosts: hostList } : {}),
    })
  }

  const serverReason =
    save.error instanceof ApiError && save.error.code === 'settings.call_template_invalid'
      ? (save.error.params.reason as TemplateProblem)
      : null
  const templateError =
    showErrors && problem
      ? problem === 'required'
        ? t('settings.templateRequired')
        : t(`settings.templateErrors.${problem}`)
      : serverReason
        ? t(`settings.templateErrors.${serverReason}`)
        : undefined

  return (
    <form onSubmit={submit} noValidate className="grid max-w-140 gap-6">
      {save.isError && !serverReason ? <FormAlert>{errorMessage(save.error)}</FormAlert> : null}
      <ChoiceList<Mode>
        legend={t('settings.mode')}
        value={mode}
        onValueChange={setMode}
        choices={modes.map((value) => ({
          value,
          label: t(`settings.modes.${value}`),
          description: t(`settings.modeHelp.${value}`),
        }))}
      />
      {rooms ? (
        <div className="grid gap-2">
          <FormField
            label={t('settings.template')}
            help={t('settings.templateHelp')}
            error={templateError}
          >
            <Input
              value={template}
              placeholder={t('settings.templatePlaceholder')}
              autoComplete="off"
              spellCheck={false}
              maxLength={300}
              className="font-mono text-sm"
              onChange={(event) => setTemplate(event.target.value)}
            />
          </FormField>
          {trimmed === JITSI_TEMPLATE ? null : (
            <Button
              type="button"
              size="sm"
              variant="ghost"
              className="-ml-2.5 justify-self-start text-secondary-text"
              onClick={() => setTemplate(JITSI_TEMPLATE)}
            >
              {t('settings.jitsi')}
            </Button>
          )}
          {host ? <p className="text-sm text-fg-muted">{t('settings.goesTo', { host })}</p> : null}
        </div>
      ) : null}
      {mode === 'google_meet' ? (
        <p className="text-sm text-fg-muted">
          {google ? t('settings.googleMeet') : t('settings.googleUnavailable')}
        </p>
      ) : null}
      {personal ? (
        <FormField
          label={t('settings.hosts')}
          help={t('settings.hostsHelp')}
          optional
          error={showErrors && badHost ? t('settings.hostInvalid', { host: badHost }) : undefined}
        >
          <Input
            value={hosts}
            placeholder={t('settings.hostsPlaceholder')}
            autoComplete="off"
            spellCheck={false}
            onChange={(event) => setHosts(event.target.value)}
          />
        </FormField>
      ) : null}
      {mode === 'off' ? null : (
        <FormField label={t('settings.register')} help={t('settings.registerHelp')} optional>
          <Select value={register} onChange={(event) => setRegister(event.target.value)}>
            <option value="">{t('settings.registerNone')}</option>
            {register && !registers.some((item) => item.id === register) ? (
              <option value={register}>{t('settings.registerUnknown')}</option>
            ) : null}
            {registers.map((item) => (
              <option key={item.id} value={item.id}>
                {[item.icon, item.title].filter(Boolean).join(' ')}
              </option>
            ))}
          </Select>
        </FormField>
      )}
      <section
        aria-labelledby="calls-honest"
        className="grid gap-2 rounded-lg border border-border bg-subtle px-4 py-3.5 text-sm text-fg-muted"
      >
        <h2 id="calls-honest" className="flex items-center gap-2 font-semibold text-fg">
          <ShieldCheck aria-hidden className="size-4 text-fg-subtle" />
          {t('settings.honestTitle')}
        </h2>
        <p>{t('settings.honest')}</p>
        <p>{t('settings.honestKept')}</p>
        <p>{t('settings.confidential')}</p>
      </section>
      <div>
        <Button type="submit" variant="primary" loading={save.isPending} disabled={!changed}>
          {t('settings.save')}
        </Button>
      </div>
    </form>
  )
}
