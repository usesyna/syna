import type { TFunction } from 'i18next'

/** 09:12 or 9:12 AM, in the person's time zone and the clock of their language. */
export function formatTime(iso: string, language: string): string {
  return new Intl.DateTimeFormat(language, { timeStyle: 'short' }).format(new Date(iso))
}

/** The same without AM or PM: beside a message that follows another, where the day part is known. */
export function formatClock(iso: string, language: string): string {
  return new Intl.DateTimeFormat(language, { timeStyle: 'short' })
    .formatToParts(new Date(iso))
    .filter((part) => part.type !== 'dayPeriod')
    .map((part) => part.value)
    .join('')
    .trim()
}

/** When something was last said, for a list: the time today, then the day, then the date. */
export function formatMoment(
  iso: string,
  language: string,
  t: TFunction<'conversations'>,
  now = new Date(),
): string {
  const date = new Date(iso)
  const start = (value: Date) =>
    new Date(value.getFullYear(), value.getMonth(), value.getDate()).getTime()
  const days = Math.round((start(now) - start(date)) / 86_400_000)
  if (days === 0) return formatTime(iso, language)
  if (days === 1) return t('time.yesterday')
  return new Intl.DateTimeFormat(
    language,
    days > 1 && days < 7
      ? { weekday: 'long' }
      : {
          day: 'numeric',
          month: 'short',
          year: date.getFullYear() === now.getFullYear() ? undefined : 'numeric',
        },
  ).format(date)
}

/** The local calendar day of a moment, such as 2026-11-17: what separates days in a list. */
export function dayKey(iso: string): string {
  const date = new Date(iso)
  return `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, '0')}-${String(date.getDate()).padStart(2, '0')}`
}

/** Today, Yesterday, a weekday within the week, then the date. */
export function dayLabel(
  iso: string,
  language: string,
  t: TFunction<'conversations'>,
  now = new Date(),
): string {
  const date = new Date(iso)
  const start = (value: Date) =>
    new Date(value.getFullYear(), value.getMonth(), value.getDate()).getTime()
  const days = Math.round((start(now) - start(date)) / 86_400_000)
  if (days === 0) return t('time.today')
  if (days === 1) return t('time.yesterday')
  // Every separator starts with a capital, as "Today" does: Italian writes weekdays lowercase.
  const label =
    days > 1 && days < 7
      ? new Intl.DateTimeFormat(language, { weekday: 'long' }).format(date)
      : new Intl.DateTimeFormat(language, {
          weekday: 'long',
          day: 'numeric',
          month: 'long',
          year: date.getFullYear() === now.getFullYear() ? undefined : 'numeric',
        }).format(date)
  return label.charAt(0).toLocaleUpperCase(language) + label.slice(1)
}

/** The full moment, for the title of a time: Tuesday 17 November 2026, 09:12. */
export function fullMoment(iso: string, language: string): string {
  return new Intl.DateTimeFormat(language, { dateStyle: 'full', timeStyle: 'short' }).format(
    new Date(iso),
  )
}
