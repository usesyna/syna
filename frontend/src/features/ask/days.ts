/** Conversations touched on the same recent day or in the same older month. */
export interface HistoryGroup<T> {
  /** Local midnight at the start of the group. */
  day: Date
  /** 0 for today, 1 for yesterday, and so on. */
  daysAgo: number
  monthly: boolean
  items: T[]
}

function midnight(value: Date): Date {
  return new Date(value.getFullYear(), value.getMonth(), value.getDate())
}

/** Groups items already sorted newest first. */
export function groupHistory<T>(
  items: T[],
  when: (item: T) => string,
  now: Date = new Date(),
): HistoryGroup<T>[] {
  const today = midnight(now).getTime()
  const groups: HistoryGroup<T>[] = []
  for (const item of items) {
    const day = midnight(new Date(when(item)))
    // Rounded: a day across a daylight saving change is 23 or 25 hours long.
    const daysAgo = Math.max(0, Math.round((today - day.getTime()) / 86_400_000))
    const monthly = daysAgo >= 7
    const start = monthly ? new Date(day.getFullYear(), day.getMonth(), 1) : day
    const last = groups.at(-1)
    if (last && last.monthly === monthly && last.day.getTime() === start.getTime())
      last.items.push(item)
    else groups.push({ day: start, daysAgo, monthly, items: [item] })
  }
  return groups
}

/** "Today", a weekday with its date, or a month and, when needed, its year. */
export function historyDateLabel(
  group: Pick<HistoryGroup<unknown>, 'day' | 'daysAgo' | 'monthly'>,
  language: string,
  today: string,
  now: Date = new Date(),
): string {
  if (group.daysAgo === 0) return today
  const options: Intl.DateTimeFormatOptions = {
    month: 'long',
    ...(group.monthly ? {} : { weekday: 'long', day: 'numeric' }),
    ...(group.day.getFullYear() === now.getFullYear() ? {} : { year: 'numeric' }),
  }
  const text = new Intl.DateTimeFormat(language, options).format(group.day)
  return text.charAt(0).toLocaleUpperCase(language) + text.slice(1)
}

/**
 * When an item of a group was last touched, short enough for the end of a row:
 * the time today, the short weekday within a week, then the short date.
 */
export function shortWhen(group: { daysAgo: number }, when: Date, language: string): string {
  const sameYear = when.getFullYear() === new Date().getFullYear()
  const options: Intl.DateTimeFormatOptions =
    group.daysAgo === 0
      ? { timeStyle: 'short' }
      : group.daysAgo < 7
        ? { weekday: 'short' }
        : sameYear
          ? { day: 'numeric', month: 'short' }
          : { day: 'numeric', month: 'short', year: '2-digit' }
  return new Intl.DateTimeFormat(language, options).format(when)
}
