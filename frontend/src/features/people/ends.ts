import { useTranslation } from 'react-i18next'

/*
 * The last day of an access is a date without a time, in the time zone of the workspace: the
 * server closes it at the midnight that follows.
 */

const iso = (date: Date) =>
  [date.getFullYear(), date.getMonth() + 1, date.getDate()]
    .map((part) => String(part).padStart(2, '0'))
    .join('-')

export const today = () => iso(new Date())

const inDays = (days: number) => {
  const now = new Date()
  return iso(new Date(now.getFullYear(), now.getMonth(), now.getDate() + days))
}

/** A day the server accepts: from today on, within ten years. */
export const isLastDay = (day: string) =>
  /^\d{4}-\d{2}-\d{2}$/.test(day) && day >= today() && day <= inDays(3650)

/** When the people concerned have already been told. */
export const isNear = (day: string) => day <= inDays(7)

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
