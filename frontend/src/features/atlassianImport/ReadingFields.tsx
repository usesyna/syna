import { useTranslation } from 'react-i18next'
import { FormField } from '@/components/ui/FormField'
import { Select } from '@/components/ui/Input'
import type { Reading } from './api'

const ZONES = Intl.supportedValuesOf('timeZone')
const NESTED = { said: null, yes: true, no: false } as const

/** What only the admin knows of the old server, and the backup may not say. */
export function ReadingFields({
  value,
  onChange,
}: {
  value: Reading
  onChange: (value: Reading) => void
}) {
  const { t } = useTranslation('atlassianImport')
  // A zone this browser has another name for stays in the list.
  const zones =
    value.timezone && !ZONES.includes(value.timezone) ? [value.timezone, ...ZONES] : ZONES
  const nested = (Object.keys(NESTED) as (keyof typeof NESTED)[]).find(
    (key) => NESTED[key] === value.nested_groups,
  )
  return (
    <div className="grid gap-4 sm:grid-cols-2">
      <FormField label={t('reading.timezone')} help={t('reading.timezoneHelp')}>
        <Select
          value={value.timezone ?? ''}
          onChange={(event) => onChange({ ...value, timezone: event.target.value || null })}
        >
          <option value="">{t('reading.asBackup')}</option>
          {zones.map((zone) => (
            <option key={zone} value={zone}>
              {zone.replaceAll('_', ' ')}
            </option>
          ))}
        </Select>
      </FormField>
      <FormField label={t('reading.nested')} help={t('reading.nestedHelp')}>
        <Select
          value={nested}
          onChange={(event) =>
            onChange({
              ...value,
              nested_groups: NESTED[event.target.value as keyof typeof NESTED],
            })
          }
        >
          <option value="said">{t('reading.asBackup')}</option>
          <option value="yes">{t('reading.nestedYes')}</option>
          <option value="no">{t('reading.nestedNo')}</option>
        </Select>
      </FormField>
    </div>
  )
}
