/** A run of conversations last touched on the same calendar day, newest first. */
export interface DayGroup<T> {
  /** Midnight of that day, local time. */
  day: Date
  /** 0 for today, 1 for yesterday, and so on. */
  daysAgo: number
  items: T[]
}

function midnight(value: Date): Date {
  return new Date(value.getFullYear(), value.getMonth(), value.getDate())
}

/** Groups items, already sorted newest first, by the local day of `when`. */
export function groupByDay<T>(
  items: T[],
  when: (item: T) => string,
  now: Date = new Date(),
): DayGroup<T>[] {
  const today = midnight(now).getTime()
  const groups: DayGroup<T>[] = []
  for (const item of items) {
    const day = midnight(new Date(when(item)))
    const last = groups.at(-1)
    if (last && last.day.getTime() === day.getTime()) last.items.push(item)
    else {
      // Rounded: a day across a daylight saving change is 23 or 25 hours long.
      const daysAgo = Math.max(0, Math.round((today - day.getTime()) / 86_400_000))
      groups.push({ day, daysAgo, items: [item] })
    }
  }
  return groups
}

/** "Today", "Yesterday", the weekday within a week, then the date. */
export function dayLabel(
  group: { day: Date; daysAgo: number },
  language: string,
  words: { today: string; yesterday: string },
): string {
  if (group.daysAgo === 0) return words.today
  if (group.daysAgo === 1) return words.yesterday
  const sameYear = group.day.getFullYear() === new Date().getFullYear()
  const options: Intl.DateTimeFormatOptions =
    group.daysAgo < 7
      ? { weekday: 'long' }
      : sameYear
        ? { day: 'numeric', month: 'long' }
        : { day: 'numeric', month: 'long', year: 'numeric' }
  const text = new Intl.DateTimeFormat(language, options).format(group.day)
  return text.charAt(0).toLocaleUpperCase(language) + text.slice(1)
}
