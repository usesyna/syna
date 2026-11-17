import { useTranslation } from 'react-i18next'
import { Switch } from '@/components/ui/Checkbox'
import { FormField } from '@/components/ui/FormField'
import { Select } from '@/components/ui/Input'
import type { Settings } from '../api'
import { delayChoices } from '../preferences'
import { useSave } from './useChange'

export function EmailSection({ settings }: { settings: Settings }) {
  const { t } = useTranslation('notifications')
  const { save } = useSave()
  if (!settings.email_available) {
    return <p className="max-w-[60ch] text-sm text-fg-muted">{t('settings.email.unavailable')}</p>
  }
  return (
    <div className="grid max-w-[34rem] gap-5">
      <Switch
        label={t('settings.email.switch')}
        checked={settings.email_enabled}
        onCheckedChange={(checked) => save({ email_enabled: checked })}
      />
      <FormField label={t('settings.email.delay')} help={t('settings.email.delayHelp')}>
        <Select
          value={settings.email_delay_minutes}
          disabled={!settings.email_enabled}
          onChange={(event) => save({ email_delay_minutes: Number(event.target.value) })}
        >
          {delayChoices(settings.email_delay_minutes).map((minutes) => (
            <option key={minutes} value={minutes}>
              {minutes < 60
                ? t('settings.email.minutes', { count: minutes })
                : t('settings.email.hours', { count: minutes / 60 })}
            </option>
          ))}
        </Select>
      </FormField>
      {!settings.email_enabled ? (
        <p className="text-sm text-fg-subtle">{t('settings.email.offNote')}</p>
      ) : null}
    </div>
  )
}
