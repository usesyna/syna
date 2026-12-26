import { useTranslation } from 'react-i18next'
import { toFields } from '@/features/conversations/scheduled/time'

/*
 * The last day of an access is a date without a time, in the time zone of the workspace: the
 * server closes it at the midnight that follows.
 */

/** The server's limit too (`syna.workspaces.ends`). */
const MAX_DAYS = 3660

/** The day it is where the workspace is, `2027-03-31`. */
export const today = (zone: string) => toFields(new Date(), zone).date

const inDays = (days: number, zone: string) => {
  const day = new Date(`${today(zone)}T00:00:00Z`)
  day.setUTCDate(day.getUTCDate() + days)
  return day.toISOString().slice(0, 10)
}

/** A day the server accepts: from today on, within ten years. */
export const isLastDay = (day: string, zone: string) =>
  /^\d{4}-\d{2}-\d{2}$/.test(day) && day >= today(zone) && day <= inDays(MAX_DAYS, zone)

/** When the people concerned have already been told. */
export const isNear = (day: string, zone: string) => day <= inDays(7, zone)

/** "until 31 March", with the year when it is not this one. */
export function useUntilWords() {
  const { t, i18n } = useTranslation('settings')
  return (day: string) => {
    const [year, month, date] = day.split('-').map(Number) as [number, number, number]
    const text = new Intl.DateTimeFormat(i18n.language, {
      day: 'numeric',
      month: 'long',
      year: year === new Date().getFullYear() ? undefined : 'numeric',
    }).format(new Date(year, month - 1, date))
    // Italian says "fino all'8" and "fino all'11".
    const vowel = i18n.language.startsWith('it') && (date === 8 || date === 11)
    return t(vowel ? 'wsPeople.ends.untilVowel' : 'wsPeople.ends.until', { date: text })
  }
}
