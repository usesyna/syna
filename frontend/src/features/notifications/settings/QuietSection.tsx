import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Button } from '@/components/ui/Button'
import { Switch } from '@/components/ui/Checkbox'
import { FormField } from '@/components/ui/FormField'
import { Input, Select } from '@/components/ui/Input'
import { formatDateTime } from '@/lib/format'
import type { Settings } from '../api'
import {
  DEFAULT_QUIET,
  activePause,
  overnight,
  pausePresets,
  quietChange,
  timeZones,
  toClock,
} from '../preferences'
import { useSave } from './useChange'

/** Do-not-disturb hours every day, in a time zone, and a pause for a while. */
export function QuietSection({ settings }: { settings: Settings }) {
  const { t, i18n } = useTranslation('notifications')
  const { save, pending } = useSave({ optimistic: false })
  const [from, setFrom] = useState(toClock(settings.quiet_from))
  const [until, setUntil] = useState(toClock(settings.quiet_until))
  const [now] = useState(() => new Date())
  const on = Boolean(settings.quiet_from && settings.quiet_until)
  const pause = activePause(settings, now)

  const result = on ? quietChange(from, until) : null
  const problem = result && 'problem' in result ? result.problem : null
  const changed = from !== toClock(settings.quiet_from) || until !== toClock(settings.quiet_until)

  return (
    <div className="grid max-w-[34rem] gap-6">
      <div className="grid gap-4">
        <Switch
          label={t('settings.quiet.switch')}
          checked={on}
          disabled={pending}
          onCheckedChange={(checked) =>
            save(
              checked
                ? { quiet_from: DEFAULT_QUIET.from, quiet_until: DEFAULT_QUIET.until }
                : { quiet_from: null, quiet_until: null },
            )
          }
        />
        {on ? (
          <>
            <div className="grid grid-cols-2 gap-3">
              <FormField label={t('settings.quiet.from')}>
                <Input
                  type="time"
                  value={from}
                  disabled={pending}
                  onChange={(event) => setFrom(event.target.value)}
                />
              </FormField>
              <FormField label={t('settings.quiet.until')}>
                <Input
                  type="time"
                  value={until}
                  disabled={pending}
                  onChange={(event) => setUntil(event.target.value)}
                />
              </FormField>
            </div>
            {problem ? (
              <p role="alert" className="text-xs text-danger-text">
                {t(`settings.quiet.problem.${problem}`)}
              </p>
            ) : (
              <p className="text-xs text-fg-subtle">
                {overnight(from, until)
                  ? t('settings.quiet.overnight', { from, until })
                  : t('settings.quiet.sameDay', { from, until })}
              </p>
            )}
            {changed ? (
              <div>
                <Button
                  size="sm"
                  variant="primary"
                  loading={pending}
                  disabled={!result || 'problem' in result}
                  onClick={() => result && 'change' in result && save(result.change)}
                >
                  {t('settings.quiet.save')}
                </Button>
              </div>
            ) : null}
          </>
        ) : null}
        <FormField label={t('settings.quiet.zone')} help={t('settings.quiet.zoneHelp')}>
          <Select
            value={settings.time_zone}
            disabled={pending}
            onChange={(event) => save({ time_zone: event.target.value })}
          >
            {timeZones(settings.time_zone).map((zone) => (
              <option key={zone} value={zone}>
                {zone.replace(/_/g, ' ')}
              </option>
            ))}
          </Select>
        </FormField>
      </div>

      <div className="grid gap-2">
        <h3 className="text-sm font-semibold">{t('settings.pause.title')}</h3>
        {pause ? (
          <div className="flex flex-wrap items-center gap-3">
            <p className="text-sm text-fg-muted">
              {t('settings.pause.until', { when: formatDateTime(pause, i18n.language) })}
            </p>
            <Button size="sm" disabled={pending} onClick={() => save({ paused_until: null })}>
              {t('settings.pause.resume')}
            </Button>
          </div>
        ) : (
          <>
            <p className="text-sm text-fg-subtle">{t('settings.pause.help')}</p>
            <div className="flex flex-wrap gap-2">
              {pausePresets(now).map((preset) => (
                <Button
                  key={preset.id}
                  size="sm"
                  disabled={pending}
                  onClick={() => save({ paused_until: preset.until.toISOString() })}
                >
                  {t(`settings.pause.${preset.id}`)}
                </Button>
              ))}
            </div>
          </>
        )}
      </div>
    </div>
  )
}
