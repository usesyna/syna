import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { isAdminRole } from '@/api/hooks'
import { Button } from '@/components/ui/Button'
import { FormField } from '@/components/ui/FormField'
import { Input, Select } from '@/components/ui/Input'
import { browserZone } from '@/features/conversations/scheduled/time'
import { useNotificationSettings, useUpdateSettings } from '@/features/notifications/api'
import type { Settings, SettingsChange } from '@/features/notifications/api'
import {
  activePause,
  DEFAULT_QUIET,
  delayChoices,
  overnight,
  pausePresets,
  quietChange,
  timeZones,
  toClock,
} from '@/features/notifications/preferences'
import type { PausePreset } from '@/features/notifications/preferences'
import { useWorkspaceRules, useWorkspaceSettings } from '@/features/settings/api'
import { useCurrentWorkspace } from '@/features/shell/WorkspaceContext'
import { useWorkspaceLabel } from '@/features/shell/workspaceLabel'
import { formatDate } from '@/lib/format'
import { useSaveLine } from '../lines/context'
import { Choices, Help } from '../lines/controls'
import { Advanced, Line, LineError, OutsideSearch, Section } from '../lines/Line'
import { useLineName } from '../lines/names'
import type { LineId } from '../lines/registry'
import { SettingsPage } from '../lines/SettingsPage'
import { BriefingLine } from './notifications/BriefingLine'
import { CalendarLine } from './notifications/CalendarLine'
import { ConversationsLine } from './notifications/ConversationsLine'
import { PushLine } from './notifications/PushLine'
import { touch } from './pieces'

export default function NotificationsPage() {
  const { t } = useTranslation('settings')
  const query = useNotificationSettings()
  const data = query.data
  // Until the settings arrive, or when they cannot be read, a line shows only its name.
  const empty = (id: LineId) => <Line id={id} value={query.isError ? '' : undefined} />
  return (
    <SettingsPage page="you.notifications">
      {query.isError ? (
        <OutsideSearch>
          <LineError error={query.error} onRetry={() => void query.refetch()} />
        </OutsideSearch>
      ) : null}
      <Section title={t('youNotifications.sections.where')}>
        <Line id="you.bell" fixed value={t('youNotifications.bell.value')} />
        {data ? <PushLine settings={data} /> : empty('you.push')}
        {data ? <EmailLine settings={data} /> : empty('you.emailDelay')}
      </Section>
      <Section title={t('youNotifications.sections.quiet')}>
        {data ? <QuietLine settings={data} /> : empty('you.quiet')}
        {data ? <PauseLine settings={data} /> : empty('you.pause')}
      </Section>
      <Section title={t('youNotifications.sections.what')}>
        <ConversationsLine />
        {data ? <BriefingLine settings={data} /> : empty('you.briefing')}
      </Section>
      <Advanced>
        {data ? <TextLine settings={data} /> : empty('you.notificationText')}
        {data ? <TimeZoneLine settings={data} /> : empty('you.timeZone')}
        <CalendarLine />
      </Advanced>
    </SettingsPage>
  )
}

/** Saves a change of the notifications from a line, with the step back when it has one. */
function useSaveSettings(id: LineId, { optimistic = true } = {}) {
  const { save, saving } = useSaveLine(id)
  const { mutateAsync } = useUpdateSettings({ optimistic })
  return {
    saving,
    change: (next: SettingsChange, back: SettingsChange, keepOpen = false) =>
      void save(() => mutateAsync(next), { undo: () => mutateAsync(back), keepOpen }),
  }
}

function EmailLine({ settings }: { settings: Settings }) {
  const { t } = useTranslation('settings')
  const label = useLineName()('you.emailDelay')
  const { change, saving } = useSaveSettings('you.emailDelay')
  if (!settings.email_available)
    return <Line id="you.emailDelay" fixed value={t('youNotifications.email.unavailable')} />
  const { email_enabled, email_delay_minutes } = settings
  const nameOf = (minutes: number) =>
    minutes === 30
      ? t('youNotifications.email.halfHour')
      : minutes === 60
        ? t('youNotifications.email.hour')
        : minutes === 180
          ? t('youNotifications.email.threeHours')
          : t('youNotifications.email.minutes', { count: minutes })
  return (
    <Line
      id="you.emailDelay"
      value={
        email_enabled
          ? t('youNotifications.email.value', { choice: nameOf(email_delay_minutes) })
          : t('youNotifications.email.never')
      }
    >
      <div className="grid gap-2.5">
        <Choices
          label={label}
          value={email_enabled ? String(email_delay_minutes) : 'never'}
          disabled={saving}
          onChoose={(next) =>
            change(
              next === 'never'
                ? { email_enabled: false }
                : { email_enabled: true, email_delay_minutes: Number(next) },
              { email_enabled, email_delay_minutes },
            )
          }
          options={[
            { value: 'never', label: t('youNotifications.email.never') },
            ...delayChoices(email_delay_minutes).map((minutes) => ({
              value: String(minutes),
              label: nameOf(minutes),
            })),
          ]}
        />
        <Help>{t('youNotifications.email.help')}</Help>
      </div>
    </Line>
  )
}

function QuietLine({ settings }: { settings: Settings }) {
  const { t } = useTranslation('settings')
  const label = useLineName()('you.quiet')
  const { change, saving } = useSaveSettings('you.quiet', { optimistic: false })
  const from = toClock(settings.quiet_from)
  const to = toClock(settings.quiet_until)
  const on = Boolean(from && to)
  const back = { quiet_from: settings.quiet_from, quiet_until: settings.quiet_until }
  return (
    <Line
      id="you.quiet"
      value={
        on ? t('youNotifications.quiet.value', { from, to }) : t('youNotifications.quiet.none')
      }
    >
      <div className="grid gap-3">
        <Choices
          label={label}
          value={on ? 'on' : 'off'}
          disabled={saving}
          onChoose={(next) =>
            change(
              next === 'on'
                ? { quiet_from: DEFAULT_QUIET.from, quiet_until: DEFAULT_QUIET.until }
                : { quiet_from: null, quiet_until: null },
              back,
              true,
            )
          }
          options={[
            { value: 'on', label: t('youNotifications.quiet.on') },
            { value: 'off', label: t('youNotifications.quiet.off') },
          ]}
        />
        {on ? (
          // Keyed by the saved hours, so a change from another device shows here.
          <QuietHours
            key={`${from}|${to}`}
            from={from}
            to={to}
            saving={saving}
            onSave={(next) => change(next, back, true)}
          />
        ) : null}
        <Help>{t('youNotifications.quiet.help')}</Help>
      </div>
    </Line>
  )
}

function QuietHours({
  from: savedFrom,
  to: savedTo,
  saving,
  onSave,
}: {
  from: string
  to: string
  saving: boolean
  onSave: (change: SettingsChange) => void
}) {
  const { t } = useTranslation('settings')
  const { t: tOld } = useTranslation('notifications')
  const [from, setFrom] = useState(savedFrom)
  const [to, setTo] = useState(savedTo)
  // Hours emptied by hand are missing hours: "Never" is its own choice.
  const result = from || to ? quietChange(from, to) : { problem: 'incomplete' as const }
  const changed = from !== savedFrom || to !== savedTo
  return (
    <form
      noValidate
      className="grid gap-2"
      onSubmit={(event) => {
        event.preventDefault()
        if (changed && 'change' in result) onSave(result.change)
      }}
    >
      <div className="flex flex-wrap items-end gap-3">
        <FormField label={t('youNotifications.quiet.from')}>
          <Input
            type="time"
            value={from}
            className="w-32 max-[760px]:h-11"
            onChange={(event) => setFrom(event.target.value)}
          />
        </FormField>
        <FormField
          label={<span className="first-letter:uppercase">{t('youNotifications.quiet.to')}</span>}
        >
          <Input
            type="time"
            value={to}
            className="w-32 max-[760px]:h-11"
            onChange={(event) => setTo(event.target.value)}
          />
        </FormField>
        {overnight(from, to) ? (
          <span className="flex h-(--control-md) items-center text-sm text-fg-muted max-[760px]:h-11">
            {t('youNotifications.quiet.nextDay')}
          </span>
        ) : null}
        {changed ? (
          <Button
            type="submit"
            variant="primary"
            className={touch}
            loading={saving}
            disabled={'problem' in result}
          >
            {t('page.save')}
          </Button>
        ) : null}
      </div>
      {'problem' in result ? (
        <p role="alert" className="text-sm text-danger-text">
          {tOld(`settings.quiet.problem.${result.problem}`)}
        </p>
      ) : null}
    </form>
  )
}

function PauseLine({ settings }: { settings: Settings }) {
  const { t, i18n } = useTranslation('settings')
  const label = useLineName()('you.pause')
  const { change, saving } = useSaveSettings('you.pause', { optimistic: false })
  const [now] = useState(() => new Date())
  const until = activePause(settings, now)
  let value = t('youNotifications.pause.none')
  if (until) {
    const time = new Intl.DateTimeFormat(i18n.language, { timeStyle: 'short' }).format(until)
    const tomorrow = new Date(now)
    tomorrow.setDate(now.getDate() + 1)
    value =
      until.toDateString() === now.toDateString()
        ? t('youNotifications.pause.untilToday', { time })
        : until.toDateString() === tomorrow.toDateString()
          ? t('youNotifications.pause.untilTomorrow', { time })
          : t('youNotifications.pause.untilDay', { day: formatDate(until, i18n.language), time })
  }
  return (
    <Line id="you.pause" value={value}>
      <div className="grid gap-2.5">
        <Choices<'none' | PausePreset['id']>
          label={label}
          value={until ? null : 'none'}
          disabled={saving}
          onChoose={(next) => {
            const end = pausePresets(new Date()).find((preset) => preset.id === next)?.until
            change(
              { paused_until: end?.toISOString() ?? null },
              { paused_until: until ? settings.paused_until : null },
            )
          }}
          options={(['none', 'hour', 'tomorrow', 'week'] as const).map((id) => ({
            value: id,
            label: t(`youNotifications.pause.${id}`),
          }))}
        />
        <Help>{t('youNotifications.pause.help')}</Help>
      </div>
    </Line>
  )
}

/** What the workspace on screen decided, as far as the person may know it. */
function useWorkspaceText(): 'summary' | 'full' | undefined {
  const workspace = useCurrentWorkspace()
  const manages = isAdminRole(workspace.role)
  const settings = useWorkspaceSettings(workspace.id, manages).data
  const rules = useWorkspaceRules(workspace.id, !manages && workspace.role !== 'guest').data
  const limit = settings?.notification_text_limit ?? rules?.notification_text_limit
  // The limit wins over the default, and members read only the limit.
  return limit === 'summary' ? 'summary' : settings?.notification_text
}

function TextLine({ settings }: { settings: Settings }) {
  const { t } = useTranslation('settings')
  const label = useLineName()('you.notificationText')
  const workspace = useWorkspaceLabel()(useCurrentWorkspace())
  const decided = useWorkspaceText()
  const { change, saving } = useSaveSettings('you.notificationText')
  const value = settings.message_text ?? 'space'
  return (
    <Line id="you.notificationText" value={t(`youNotifications.text.${value}`)}>
      <Choices<'space' | 'summary' | 'full'>
        label={label}
        value={value}
        disabled={saving}
        onChoose={(next) =>
          change(
            { message_text: next === 'space' ? null : next },
            { message_text: settings.message_text },
          )
        }
        options={[
          {
            value: 'space',
            label: t('youNotifications.text.space'),
            hint: decided
              ? t(`youNotifications.text.${decided === 'full' ? 'spaceFull' : 'spaceSummary'}`, {
                  workspace,
                })
              : undefined,
          },
          {
            value: 'summary',
            label: t('youNotifications.text.summary'),
            hint: t('youNotifications.text.summaryHint'),
          },
          {
            value: 'full',
            label: t('youNotifications.text.full'),
            hint: t('youNotifications.text.fullHint'),
          },
        ]}
      />
    </Line>
  )
}

const spoken = (zone: string) => zone.replace(/_/g, ' ')

function TimeZoneLine({ settings }: { settings: Settings }) {
  const { t } = useTranslation('settings')
  const label = useLineName()('you.timeZone')
  const { change, saving } = useSaveSettings('you.timeZone', { optimistic: false })
  const current = settings.time_zone
  const here = browserZone()
  const choose = (time_zone: string) => change({ time_zone }, { time_zone: current })
  return (
    <Line id="you.timeZone" value={spoken(current)}>
      <div className="grid justify-items-start gap-3">
        <Select
          aria-label={label}
          className="w-80 max-w-full max-[760px]:[&_select]:h-11"
          value={current}
          disabled={saving}
          onChange={(event) => choose(event.target.value)}
        >
          {timeZones(current).map((zone) => (
            <option key={zone} value={zone}>
              {spoken(zone)}
            </option>
          ))}
        </Select>
        {current !== here ? (
          <Button size="sm" className={touch} disabled={saving} onClick={() => choose(here)}>
            {t('youNotifications.timeZone.here', { zone: spoken(here) })}
          </Button>
        ) : null}
        <Help>{t('youNotifications.timeZone.help')}</Help>
      </div>
    </Line>
  )
}
