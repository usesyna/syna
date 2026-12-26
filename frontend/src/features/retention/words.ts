import type { TFunction } from 'i18next'

type T = TFunction<'retention'>

/** "90 days", "1 year", "Forever". */
export function periodText(t: T, days: number | null): string {
  if (days === null) return t('period.forever')
  return days % 365 === 0
    ? t('period.years', { count: days / 365 })
    : t('period.days', { count: days })
}
