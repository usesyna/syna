/*
 * Dates as people type them after "@": "domani alle 9", "fri 14:30", "24/12", "2026-12-24".
 * A date is kept as a day (`2026-12-24`) or as a moment with the time zone it was written in
 * (`2026-12-24T09:00+01:00`), as the server reads them (backend pages/dates.py).
 */

const pad = (value: number) => String(value).padStart(2, '0')

export function dayOf(date: Date): string {
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}`
}

/** A moment of the local clock, with its time zone. */
export function momentOf(date: Date): string {
  const offset = -date.getTimezoneOffset()
  const zone = `${offset < 0 ? '-' : '+'}${pad(Math.floor(Math.abs(offset) / 60))}:${pad(Math.abs(offset) % 60)}`
  return `${dayOf(date)}T${pad(date.getHours())}:${pad(date.getMinutes())}${zone}`
}

/** The day and the hour of a stored date on the local clock, for the fields that change it. */
export function fieldsOf(value: string): { day: string; time: string } {
  if (!value.includes('T')) return { day: value, time: '' }
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return { day: '', time: '' }
  return { day: dayOf(date), time: `${pad(date.getHours())}:${pad(date.getMinutes())}` }
}

export function fromFields(day: string, time: string): string | null {
  if (!/^\d{4}-\d{2}-\d{2}$/.test(day)) return null
  if (!time) return day
  const date = new Date(`${day}T${time}`)
  return Number.isNaN(date.getTime()) ? null : momentOf(date)
}

/** How a date reads in the text: with the year only when it is not this one. */
export function dateLabel(value: string, language: string, now = new Date()): string {
  const timed = value.includes('T')
  const date = new Date(timed ? value : `${value}T00:00`)
  if (Number.isNaN(date.getTime())) return value
  return new Intl.DateTimeFormat(language, {
    weekday: 'short',
    day: 'numeric',
    month: 'short',
    ...(date.getFullYear() === now.getFullYear() ? {} : { year: 'numeric' }),
    ...(timed ? { hour: '2-digit', minute: '2-digit' } : {}),
  }).format(date)
}

const WORDS: [string, number][] = [
  ['oggi', 0],
  ['today', 0],
  ['domani', 1],
  ['tomorrow', 1],
  ['dopodomani', 2],
]
const plain = (text: string) =>
  text
    .normalize('NFD')
    .replace(/\p{Diacritic}/gu, '')
    .toLocaleLowerCase()
    .trim()

const names = (options: Intl.DateTimeFormatOptions, dates: Date[]) =>
  ['it', 'en'].flatMap((language) =>
    dates.map((date, index) => ({
      name: plain(new Intl.DateTimeFormat(language, options).format(date)),
      index,
    })),
  )
// 2023-01-01 is a Sunday, as the first day of `getDay`.
const WEEKDAYS = names(
  { weekday: 'long' },
  Array.from({ length: 7 }, (_, index) => new Date(2023, 0, 1 + index)),
)
const MONTHS = names(
  { month: 'long' },
  Array.from({ length: 12 }, (_, index) => new Date(2023, index, 1)),
)

const starts = (name: string, typed: string) => typed.length >= 3 && name.startsWith(typed)

function real(year: number, month: number, day: number): Date | null {
  const date = new Date(year, month - 1, day)
  return date.getMonth() === month - 1 && date.getDate() === day ? date : null
}

function daysOf(typed: string, now: Date): Date[] {
  const after = (days: number) => new Date(now.getFullYear(), now.getMonth(), now.getDate() + days)
  const one = (date: Date | null) => (date ? [date] : [])
  // Without a year, the next time that day comes.
  const next = (month: number, day: number) => {
    const date = real(now.getFullYear(), month, day)
    return date && date < after(0) ? real(now.getFullYear() + 1, month, day) : date
  }
  let match = /^(\d{4})-(\d{1,2})-(\d{1,2})$/.exec(typed)
  if (match) return one(real(Number(match[1]), Number(match[2]), Number(match[3])))
  match = /^(\d{1,2})[/.-](\d{1,2})(?:[/.-](\d{4}))?$/.exec(typed)
  if (match) {
    let [day, month] = [Number(match[1]), Number(match[2])]
    if (month > 12) [day, month] = [month, day]
    return one(match[3] ? real(Number(match[3]), month, day) : next(month, day))
  }
  match = /^(?:(\d{1,2}) ([a-z]+)|([a-z]+) (\d{1,2}))(?: (\d{4}))?$/.exec(typed)
  if (match) {
    const month = MONTHS.find(({ name }) => starts(name, match![2] ?? match![3] ?? ''))
    const day = Number(match[1] ?? match[4])
    if (!month) return []
    return one(match[5] ? real(Number(match[5]), month.index + 1, day) : next(month.index + 1, day))
  }
  const days = [
    ...WORDS.filter(([word]) => starts(word, typed)).map(([, count]) => count),
    ...WEEKDAYS.filter(({ name }) => starts(name, typed)).map(
      ({ index }) => (index - now.getDay() + 7) % 7 || 7,
    ),
  ]
  return [...new Set(days)].slice(0, 3).map(after)
}

/** The dates a text may stand for: days, or moments when it names an hour. */
export function typedDates(query: string, now = new Date()): string[] {
  const typed = plain(query).replace(/\s+/g, ' ')
  const whole = daysOf(typed, now)
  if (whole.length) return whole.map(dayOf)
  const match = /^(.*?) ?(?:(alle|all'|ore|h|at) ?)?(\d{1,2})(?:[:.](\d{2}))? ?(am|pm)?$/.exec(
    typed,
  )
  if (!match) return []
  const [, before = '', word, hours, minutes = '0', half] = match
  let hour = Number(hours)
  if (half && hour <= 12) hour = (hour % 12) + (half === 'pm' ? 12 : 0)
  if (hour > 23 || Number(minutes) > 59) return []
  const at = (day: Date) =>
    new Date(day.getFullYear(), day.getMonth(), day.getDate(), hour, Number(minutes))
  if (before) return daysOf(before, now).map((day) => momentOf(at(day)))
  // An hour alone: the next time it comes. A number alone is not one.
  if (!word && !match[4] && !half) return []
  const today = at(now)
  return [momentOf(today > now ? today : at(new Date(now.getTime() + 86_400_000)))]
}
