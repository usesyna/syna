/*
 * Day arithmetic for date cells, calendars and timelines. A day is handled as
 * a local Date at midnight; the API speaks ISO days (`YYYY-MM-DD`) and UTC
 * instants (`YYYY-MM-DDTHH:MM:SSZ`).
 */

export const DAY_MS = 86_400_000

const ISO_DAY = /^(\d{4})-(\d{2})-(\d{2})$/

export function isDayString(value: string): boolean {
  return ISO_DAY.test(value)
}

/** A day string or an instant as a local Date (days at local midnight). */
export function parseIso(value: string): Date {
  const day = ISO_DAY.exec(value)
  if (day) return new Date(Number(day[1]), Number(day[2]) - 1, Number(day[3]))
  return new Date(value)
}

/** The local day of a date, as `YYYY-MM-DD`. */
export function toIsoDay(date: Date): string {
  const y = date.getFullYear()
  const m = String(date.getMonth() + 1).padStart(2, '0')
  const d = String(date.getDate()).padStart(2, '0')
  return `${String(y).padStart(4, '0')}-${m}-${d}`
}

/** An instant as the API stores it: UTC, to the second. */
export function toIsoInstant(date: Date): string {
  return `${date.toISOString().slice(0, 19)}Z`
}

export function startOfDay(date: Date): Date {
  return new Date(date.getFullYear(), date.getMonth(), date.getDate())
}

export function addDays(date: Date, days: number): Date {
  const next = new Date(date)
  next.setDate(next.getDate() + days)
  return next
}

/** Adds months, keeping the day of the month where it exists (31 Jan + 1 month = 28/29 Feb). */
export function addMonths(date: Date, months: number): Date {
  const target = new Date(date.getFullYear(), date.getMonth() + months, 1)
  const last = new Date(target.getFullYear(), target.getMonth() + 1, 0).getDate()
  target.setDate(Math.min(date.getDate(), last))
  target.setHours(date.getHours(), date.getMinutes(), date.getSeconds(), date.getMilliseconds())
  return target
}

export function startOfMonth(date: Date): Date {
  return new Date(date.getFullYear(), date.getMonth(), 1)
}

/** The first day of the week holding `date`; `weekStartsOn` 1 is Monday, 0 Sunday. */
export function startOfWeek(date: Date, weekStartsOn = 1): Date {
  const day = startOfDay(date)
  const offset = (day.getDay() - weekStartsOn + 7) % 7
  return addDays(day, -offset)
}

export function isSameDay(a: Date, b: Date): boolean {
  return (
    a.getFullYear() === b.getFullYear() &&
    a.getMonth() === b.getMonth() &&
    a.getDate() === b.getDate()
  )
}

/** Whole days from `a` to `b`, counted on the calendar (daylight saving does not shift it). */
export function daysBetween(a: Date, b: Date): number {
  const utcA = Date.UTC(a.getFullYear(), a.getMonth(), a.getDate())
  const utcB = Date.UTC(b.getFullYear(), b.getMonth(), b.getDate())
  return Math.round((utcB - utcA) / DAY_MS)
}

/** The six weeks a month view shows, starting on the first day of the week. */
export function monthGrid(month: Date, weekStartsOn = 1): Date[][] {
  const first = startOfWeek(startOfMonth(month), weekStartsOn)
  return Array.from({ length: 6 }, (_, week) =>
    Array.from({ length: 7 }, (_, day) => addDays(first, week * 7 + day)),
  )
}

/** The seven days of the week holding `date`. */
export function weekDays(date: Date, weekStartsOn = 1): Date[] {
  const first = startOfWeek(date, weekStartsOn)
  return Array.from({ length: 7 }, (_, day) => addDays(first, day))
}

/** The first day of the week in a locale: Monday in most of Europe, Sunday in the US. */
export function weekStartFor(locale: string): number {
  try {
    const info = (
      new Intl.Locale(locale) as Intl.Locale & { getWeekInfo?: () => { firstDay: number } }
    ).getWeekInfo?.()
    if (info) return info.firstDay % 7
  } catch {
    // unknown locale
  }
  return /^en-(US|CA)|^en$/.test(locale) ? 0 : 1
}

/** Moves a stored date by whole days, keeping it a day or an instant. */
export function shiftIso(value: string, days: number): string {
  if (isDayString(value)) return toIsoDay(addDays(parseIso(value), days))
  return toIsoInstant(new Date(new Date(value).getTime() + days * DAY_MS))
}

/** The span of a date cell as local days, end included; null when empty. */
export function daySpan(value: { start: string; end: string | null } | null | undefined): {
  start: Date
  end: Date
} | null {
  if (!value?.start) return null
  const start = startOfDay(parseIso(value.start))
  const end = value.end ? startOfDay(parseIso(value.end)) : start
  return end < start ? { start, end: start } : { start, end }
}

export type TimelineScale = 'week' | 'month' | 'quarter'

/** Pixels per day on a timeline. */
export const DAY_WIDTH: Record<TimelineScale, number> = { week: 64, month: 24, quarter: 8 }

/** The days a timeline shows around a moment, from the start of a period before to after. */
export function timelineRange(center: Date, scale: TimelineScale): { start: Date; days: number } {
  const months = scale === 'week' ? 2 : scale === 'month' ? 6 : 15
  const start = startOfMonth(addMonths(center, -Math.floor(months / 3)))
  const end = startOfMonth(addMonths(start, months))
  return { start, days: daysBetween(start, end) }
}

export interface SpanItem {
  id: string
  start: Date
  end: Date
}

export interface PlacedSpan {
  id: string
  /** First column, from 0, within the days laid out. */
  column: number
  /** Number of columns covered. */
  span: number
  lane: number
  /** The item goes on before or after the days laid out. */
  continuesBefore: boolean
  continuesAfter: boolean
}

/**
 * Places spans of days on `days` consecutive columns from `first`, each on
 * the lowest lane free for its whole length: longer items first, so that
 * they keep to the top as calendars do.
 */
export function layoutSpans(items: SpanItem[], first: Date, days: number): PlacedSpan[] {
  const last = addDays(first, days - 1)
  const visible = items
    .filter((item) => item.end >= first && item.start <= last)
    .map((item) => {
      const start = item.start < first ? first : item.start
      const end = item.end > last ? last : item.end
      return {
        item,
        column: daysBetween(first, start),
        span: daysBetween(start, end) + 1,
      }
    })
    .sort((a, b) => a.column - b.column || b.span - a.span || a.item.id.localeCompare(b.item.id))
  const lanes: number[][] = []
  return visible.map(({ item, column, span }) => {
    let lane = 0
    while (lanes[lane]?.some((used) => used >= column && used < column + span)) lane += 1
    lanes[lane] = [...(lanes[lane] ?? []), ...Array.from({ length: span }, (_, i) => column + i)]
    return {
      id: item.id,
      column,
      span,
      lane,
      continuesBefore: item.start < first,
      continuesAfter: item.end > last,
    }
  })
}
