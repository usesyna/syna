import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { ApiError } from '@/api/client'
import { hasCapability, useInstance } from '@/api/hooks'
import {
  JITSI_TEMPLATE,
  parseHosts,
  templateHost,
  templateProblem,
  validHost,
} from '@/features/calls/links'
import type { TemplateProblem } from '@/features/calls/links'
import { useWorkspaceDatabases } from '@/features/databases/api'
import { useCurrentWorkspace } from '@/features/shell/WorkspaceContext'
import { usePageState, useSaveLine } from '../../lines/context'
import { Choices, Help, SaveField } from '../../lines/controls'
import { Line } from '../../lines/Line'
import { useLineName } from '../../lines/names'
import { useAccessTo } from '../pieces'
import { useChangeSettings } from './settings'
import type { ChatSettings } from './settings'

export type CallMode = ChatSettings['calls']
const MODES: CallMode[] = ['off', 'rooms', 'personal', 'both', 'google_meet']
const MAX_HOSTS = 20

interface CallLineProps {
  settings: Partial<ChatSettings> | undefined
}

export function CallsLine({
  settings,
  onNeedsRooms,
}: CallLineProps & {
  /** Rooms were chosen and nobody said where they are yet. */
  onNeedsRooms: (mode: CallMode) => void
}) {
  const { t } = useTranslation('settings')
  const { t: tCalls } = useTranslation('calls')
  const label = useLineName()('ws.calls')
  const { save, saving } = useSaveLine('ws.calls')
  const change = useChangeSettings()
  const mode = settings?.calls
  const template = settings?.call_link_template
  // Google Meet needs Google sign-in on the server; a choice made before stays shown.
  const instance = useInstance().data
  const google = hasCapability(instance, 'google_sign_in')
  const modes = MODES.filter((value) => value !== 'google_meet' || google || mode === value)
  const host = (template && templateHost(template)) || t('wsChat.calls.yourServer')
  const broken = mode === 'google_meet' && instance && !google
  return (
    <Line
      id="ws.calls"
      value={mode && t(`wsChat.calls.${mode}`)}
      why={broken ? tCalls('settings.googleUnavailable') : undefined}
    >
      {mode ? (
        <div className="grid gap-2.5">
          <Choices<CallMode>
            label={label}
            value={mode}
            disabled={saving}
            onChoose={(next) => {
              if ((next === 'rooms' || next === 'both') && !template) return onNeedsRooms(next)
              void save(() => change({ calls: next }), { undo: () => change({ calls: mode }) })
            }}
            options={modes.map((value) => ({
              value,
              label: t(`wsChat.calls.${value}`),
              hint: t(`wsChat.calls.${value}Hint`, { host }),
            }))}
          />
          {mode === 'google_meet' && google ? <Help>{tCalls('settings.googleMeet')}</Help> : null}
          <Help>{t('wsChat.calls.help')}</Help>
        </div>
      ) : null}
    </Line>
  )
}

export function CallRoomsLine({
  settings,
  waiting,
  onSaved,
}: CallLineProps & {
  /** The way of calling that starts as soon as the address is saved. */
  waiting: CallMode | null
  onSaved: () => void
}) {
  const { t } = useTranslation('settings')
  const { t: tCalls } = useTranslation('calls')
  const label = useLineName()('ws.callRooms')
  const { save, saving } = useSaveLine('ws.callRooms')
  const change = useChangeSettings()
  const [refused, setRefused] = useState<TemplateProblem | null>(null)
  const [typed, setTyped] = useState<string | null>(null)
  const { open } = usePageState()
  if (typed !== null && open !== 'ws.callRooms') setTyped(null)
  if (!settings) return <Line id="ws.callRooms" />
  const saved = settings.call_link_template ?? ''
  const mode = settings.calls
  // Said while typing too: where audio and video go is known before saving.
  const host = templateHost(typed ?? saved)

  function store(template: string) {
    setRefused(null)
    void save(
      async () => {
        try {
          await change({ call_link_template: template, ...(waiting ? { calls: waiting } : {}) })
        } catch (error) {
          if (error instanceof ApiError && error.code === 'settings.call_template_invalid')
            setRefused(error.params.reason as TemplateProblem)
          throw error
        }
        setTyped(null)
        onSaved()
      },
      {
        undo: () =>
          change({ call_link_template: saved || null, ...(waiting ? { calls: mode } : {}) }),
      },
    )
  }

  return (
    <Line id="ws.callRooms" value={saved || t('wsChat.callRooms.none')}>
      <div className="grid gap-2.5">
        {waiting ? <Help>{t('wsChat.callRooms.waiting')}</Help> : null}
        <SaveField
          label={label}
          value={saved}
          maxLength={300}
          autoComplete="off"
          spellCheck={false}
          placeholder={tCalls('settings.templatePlaceholder')}
          help={t('wsChat.callRooms.help')}
          validate={(value) => {
            const problem = value ? (templateProblem(value) ?? refused) : 'required'
            if (!problem) return null
            return problem === 'required'
              ? t('wsChat.callRooms.required')
              : tCalls(`settings.templateErrors.${problem}`)
          }}
          onChangeCapture={(event) => {
            setRefused(null)
            setTyped(event.currentTarget.value.trim())
          }}
          saving={saving}
          onSave={store}
        />
        {saved === JITSI_TEMPLATE && !waiting ? null : (
          <button
            type="button"
            disabled={saving}
            onClick={() => store(JITSI_TEMPLATE)}
            className="min-h-9 cursor-pointer justify-self-start rounded-xs text-sm font-semibold text-secondary-text underline-offset-3 hover:underline max-[760px]:min-h-11"
          >
            {t('wsChat.callRooms.jitsi')}
          </button>
        )}
        {host ? <Help>{tCalls('settings.goesTo', { host })}</Help> : null}
      </div>
    </Line>
  )
}

export function CallHostsLine({ settings }: CallLineProps) {
  const { t } = useTranslation('settings')
  const { t: tCalls } = useTranslation('calls')
  const label = useLineName()('ws.callHosts')
  const { save, saving } = useSaveLine('ws.callHosts')
  const change = useChangeSettings()
  const hosts = settings?.call_link_hosts
  return (
    <Line id="ws.callHosts" value={hosts && (hosts.join(', ') || t('wsChat.callHosts.all'))}>
      {hosts ? (
        <SaveField
          label={label}
          value={hosts.join(', ')}
          autoComplete="off"
          spellCheck={false}
          placeholder={tCalls('settings.hostsPlaceholder')}
          help={t('wsChat.callHosts.help')}
          validate={(text) => {
            const list = parseHosts(text)
            const wrong = list.find((host) => !validHost(host))
            if (wrong) return tCalls('settings.hostInvalid', { host: wrong })
            return list.length > MAX_HOSTS
              ? t('wsChat.callHosts.tooMany', { max: MAX_HOSTS })
              : null
          }}
          saving={saving}
          onSave={(text) =>
            void save(() => change({ call_link_hosts: parseHosts(text) }), {
              undo: () => change({ call_link_hosts: hosts }),
            })
          }
        />
      ) : null}
    </Line>
  )
}

export function CallLogLine({ settings }: CallLineProps) {
  const { t } = useTranslation('settings')
  const { t: tCalls } = useTranslation('calls')
  const label = useLineName()('ws.callLog')
  const { save, saving } = useSaveLine('ws.callLog')
  const change = useChangeSettings()
  const workspace = useCurrentWorkspace()
  const access = useAccessTo('ws.callLog')
  const databases = useWorkspaceDatabases(workspace.id, access !== 'hidden')
  const now = settings?.call_database_id ?? ''
  const tables = [...(databases.data ?? [])].sort((a, b) => a.title.localeCompare(b.title))
  const current = tables.find((table) => table.id === now)
  const nameOf = (table: { icon?: string | null; title: string }) =>
    t('wsChat.callLog.table', { name: [table.icon, table.title].filter(Boolean).join(' ') })
  const value = !settings
    ? undefined
    : !now
      ? t('wsChat.callLog.nowhere')
      : current
        ? nameOf(current)
        : databases.isPending
          ? undefined
          : tCalls('settings.registerUnknown')
  return (
    <Line id="ws.callLog" value={value}>
      {settings ? (
        <div className="max-h-80 overflow-y-auto">
          <Choices
            label={label}
            value={now || 'none'}
            disabled={saving}
            onChoose={(next) =>
              void save(() => change({ call_database_id: next === 'none' ? null : next }), {
                undo: () => change({ call_database_id: now || null }),
              })
            }
            options={[
              { value: 'none', label: t('wsChat.callLog.nowhere') },
              ...(now && !current && !databases.isPending
                ? [{ value: now, label: tCalls('settings.registerUnknown') }]
                : []),
              ...tables.map((table) => ({ value: table.id, label: nameOf(table) })),
            ]}
          />
          <Help className="mt-2">{t('wsChat.callLog.help')}</Help>
        </div>
      ) : null}
    </Line>
  )
}
