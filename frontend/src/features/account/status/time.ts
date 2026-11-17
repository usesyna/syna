/**
 * The moments a status clears and a pause of notifications ends, counted on the
 * wall clock of the person's time zone ("today" ends at their midnight, "this
 * week" at the end of their Sunday, "tomorrow morning" is 9:00 there).
 */

export type ClearAfter = 'never' | '30m' | '1h' | '2h' | '4h' | 'today' | 'week' | 'custom'
export const CLEAR_AFTER: ClearAfter[] = [
  'never',
  '30m',
  '1h',
  '2h',
  '4h',
  'today',
  'week',
  'custom',
]

export type PauseFor = '30m' | '1h' | '2h' | 'tomorrow' | 'nextWeek'
export const PAUSE_FOR: PauseFor[] = ['30m', '1h', '2h', 'tomorrow', 'nextWeek']

const MINUTE = 60_000
const MORNING = 9

/** The time zone of the browser, or UTC where the browser does not say. */
export function browserTimeZone(): string {
  try {
    return Intl.DateTimeFormat().resolvedOptions().timeZone || 'UTC'
  } catch {
    return 'UTC'
  }
}

interface Wall {
  year: number
  month: number
  day: number
  hour: number
  minute: number
  /** 0 Sunday to 6 Saturday. */
  weekday: number
}

const WEEKDAYS = ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat']

/** What the clock on the wall shows in `timeZone` at `date`. */
export function wallClock(date: Date, timeZone: string): Wall {
  const parts = new Intl.DateTimeFormat('en-US', {
    timeZone,
    hourCycle: 'h23',
    year: 'numeric',
    month: 'numeric',
    day: 'numeric',
    hour: 'numeric',
    minute: 'numeric',
    weekday: 'short',
  }).formatToParts(date)
  const part = (type: Intl.DateTimeFormatPartTypes) =>
    parts.find((item) => item.type === type)?.value ?? ''
  return {
    year: Number(part('year')),
    month: Number(part('month')),
    day: Number(part('day')),
    hour: Number(part('hour')) % 24,
    minute: Number(part('minute')),
    weekday: WEEKDAYS.indexOf(part('weekday')),
  }
}

/** The moment the wall clock of `timeZone` shows this day and time (days may overflow). */
export function atWallClock(
  timeZone: string,
  year: number,
  month: number,
  day: number,
  hour = 0,
  minute = 0,
): Date {
  const target = Date.UTC(year, month - 1, day, hour, minute)
  let guess = target
  // Two corrections settle the offset, also across a change of daylight saving time.
  for (let i = 0; i < 2; i++) {
    const shown = wallClock(new Date(guess), timeZone)
    const shownAsUtc = Date.UTC(shown.year, shown.month - 1, shown.day, shown.hour, shown.minute)
    guess += target - shownAsUtc
  }
  return new Date(guess)
}

/** The start of the day `days` after the one of `now`, in `timeZone`, at `hour`. */
function dayAfter(now: Date, timeZone: string, days: number, hour = 0): Date {
  const wall = wallClock(now, timeZone)
  return atWallClock(timeZone, wall.year, wall.month, wall.day + days, hour)
}

/** Days from `now` to the next Monday, at least one. */
function daysToMonday(now: Date, timeZone: string): number {
  const weekday = wallClock(now, timeZone).weekday
  return (8 - weekday) % 7 || 7
}

/** When a status set now with this choice clears; null for never (and custom). */
export function clearAfterMoment(choice: ClearAfter, now: Date, timeZone: string): Date | null {
  switch (choice) {
    case '30m':
      return new Date(now.getTime() + 30 * MINUTE)
    case '1h':
      return new Date(now.getTime() + 60 * MINUTE)
    case '2h':
      return new Date(now.getTime() + 120 * MINUTE)
    case '4h':
      return new Date(now.getTime() + 240 * MINUTE)
    case 'today':
      return dayAfter(now, timeZone, 1)
    case 'week':
      // The end of Sunday: the start of the next Monday.
      return dayAfter(now, timeZone, daysToMonday(now, timeZone))
    default:
      return null
  }
}

/** When a pause of notifications started now ends. */
export function pauseUntil(choice: PauseFor, now: Date, timeZone: string): Date {
  switch (choice) {
    case '30m':
      return new Date(now.getTime() + 30 * MINUTE)
    case '1h':
      return new Date(now.getTime() + 60 * MINUTE)
    case '2h':
      return new Date(now.getTime() + 120 * MINUTE)
    case 'tomorrow':
      return dayAfter(now, timeZone, 1, MORNING)
    case 'nextWeek':
      return dayAfter(now, timeZone, daysToMonday(now, timeZone), MORNING)
  }
}

/** How a moment reads after "until": its time today, tomorrow, a weekday, or a date. */
export type Until =
  | { kind: 'time'; time: string }
  | { kind: 'endOfToday' }
  | { kind: 'tomorrow'; time: string }
  | { kind: 'endOfDay'; day: string }
  | { kind: 'date'; date: string }

export function describeUntil(
  moment: Date,
  now: Date,
  locale: string,
  timeZone: string = browserTimeZone(),
): Until {
  const time = new Intl.DateTimeFormat(locale, {
    timeZone,
    hour: '2-digit',
    minute: '2-digit',
  }).format(moment)
  const wall = wallClock(moment, timeZone)
  const today = wallClock(now, timeZone)
  const dayIndex = (w: Wall) => Date.UTC(w.year, w.month - 1, w.day) / 86_400_000
  const days = dayIndex(wall) - dayIndex(today)
  // Midnight is the end of the day before: "until the end of today", "of Sunday".
  if (wall.hour === 0 && wall.minute === 0 && days >= 1) {
    if (days === 1) return { kind: 'endOfToday' }
    const before = new Date(moment.getTime() - MINUTE)
    const day = new Intl.DateTimeFormat(locale, {
      timeZone,
      ...(days <= 7 ? { weekday: 'long' } : { day: 'numeric', month: 'long' }),
    }).format(before)
    return { kind: 'endOfDay', day }
  }
  if (days <= 0) return { kind: 'time', time }
  if (days === 1) return { kind: 'tomorrow', time }
  const date = new Intl.DateTimeFormat(locale, {
    timeZone,
    ...(days < 7
      ? { weekday: 'long', hour: '2-digit', minute: '2-digit' }
      : { day: 'numeric', month: 'long', hour: '2-digit', minute: '2-digit' }),
  }).format(moment)
  return { kind: 'date', date }
}

/** The value of a `datetime-local` field for a moment, on the browser's clock. */
export function toLocalInput(date: Date): string {
  const pad = (value: number) => String(value).padStart(2, '0')
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}T${pad(
    date.getHours(),
  )}:${pad(date.getMinutes())}`
}
