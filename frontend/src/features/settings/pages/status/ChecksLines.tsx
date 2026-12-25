import { useTranslation } from 'react-i18next'
import { humanize } from '@/features/admin/status'
import type { InstanceStatus } from '@/features/admin/status'
import { formatDateTime, formatNumber } from '@/lib/format'
import { Help } from '../../lines/controls'
import { OutsideSearch, Thing } from '../../lines/Line'
import { Alarm, Facts } from './parts'

const CHECKS = ['connections', 'search_index'] as const
const NUMBERS = [
  'running',
  'overdue',
  'failed_runs_24h',
  'pending_deliveries',
  'pending',
  'failed',
  'embedded',
  'above_ceiling',
  'not_configured',
  'oldest_pending_at',
] as const

const one = <T extends string>(all: readonly T[], name: string): T | undefined =>
  all.find((item) => item === name)

/** Checks other parts of Syna add: a name and a few numbers, or that it did not answer. */
export function ChecksLines({ status, names }: { status: InstanceStatus; names: string[] }) {
  const { t, i18n } = useTranslation('settings')
  const show = (key: string, value: string | number) =>
    typeof value === 'number'
      ? formatNumber(value, i18n.language)
      : key.endsWith('_at')
        ? formatDateTime(value, i18n.language)
        : value
  return (
    <OutsideSearch>
      {names.map((name) => {
        const value: unknown = status.sections[name]
        const failed = Boolean(value && typeof value === 'object' && 'error' in value)
        const check = one(CHECKS, name)
        const title = check ? t(`serverStatus.checks.names.${check}`) : humanize(name)
        const facts =
          value && typeof value === 'object'
            ? Object.entries(value).flatMap(([key, item]: [string, unknown]) => {
                // The sentences of the server are in English and say what the numbers say.
                if (check && key === 'summary') return []
                if (typeof item !== 'number' && typeof item !== 'string') return []
                const known = one(NUMBERS, key)
                return [
                  {
                    name: known ? t(`serverStatus.checks.numbers.${known}`) : humanize(key),
                    value: show(key, item),
                  },
                ]
              })
            : []
        return (
          <Thing
            key={name}
            id={`check:${name}`}
            name={title}
            value={
              failed ? (
                <Alarm>{t('serverStatus.checks.failed')}</Alarm>
              ) : typeof value === 'number' || typeof value === 'string' ? (
                show(name, value)
              ) : (
                <span className="font-regular text-fg-muted">{t('serverStatus.checks.ok')}</span>
              )
            }
          >
            {failed ? (
              <Help>{t('serverStatus.checks.failedHelp')}</Help>
            ) : facts.length ? (
              <Facts facts={facts} />
            ) : undefined}
          </Thing>
        )
      })}
    </OutsideSearch>
  )
}
