/*
 * When a schedule fires, worked out in the browser the way the server does
 * (backend automations/schedule.py): daily or weekly at a wall-clock time of
 * the workspace's time zone, or every few minutes.
 */
import type { RuleCreate } from './api'

export type Schedule = Extract<RuleCreate['trigger'], { type: 'schedule' }>

const MINUTES_PER_DAY = 24 * 60

export function intervalMinutes(schedule: Schedule): number {
  return schedule.interval_minutes ?? 60
}

/** Maximum scheduled runs in a day or a week. */
export function scheduleRate(schedule: Schedule): { perDay: number; perWeek: number } {
  if (schedule.every === 'weekly') return { perDay: 1, perWeek: 1 }
  if (schedule.every === 'daily') return { perDay: 1, perWeek: 7 }
  const minutes = intervalMinutes(schedule)
  return {
    perDay: Math.ceil(MINUTES_PER_DAY / minutes),
    perWeek: Math.ceil((7 * MINUTES_PER_DAY) / minutes),
  }
}

const WEEKDAYS = ['monday', 'tuesday', 'wednesday', 'thursday', 'friday', 'saturday', 'sunday']

interface WallClock {
  year: number
  month: number
  day: number
  hour: number
  minute: number
  /** 0 is Monday, as in Python. */
  weekday: number
}

function wallClock(instant: number, timeZone: string): WallClock {
  const parts = new Intl.DateTimeFormat('en-US', {
    timeZone,
    hourCycle: 'h23',
    year: 'numeric',
    month: 'numeric',
    day: 'numeric',
    hour: 'numeric',
    minute: 'numeric',
    weekday: 'short',
  }).formatToParts(new Date(instant))
  const value = (type: string) => parts.find((part) => part.type === type)?.value ?? '0'
  const weekday = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'].indexOf(value('weekday'))
  return {
    year: Number(value('year')),
    month: Number(value('month')),
    day: Number(value('day')),
    hour: Number(value('hour')),
    minute: Number(value('minute')),
    weekday,
  }
}

/** The offset of a time zone at an instant, in milliseconds. */
function offset(instant: number, timeZone: string): number {
  const clock = wallClock(instant, timeZone)
  const asUtc = Date.UTC(clock.year, clock.month - 1, clock.day, clock.hour, clock.minute)
  return asUtc - Math.floor(instant / 60_000) * 60_000
}

/** The instant a wall-clock time of a time zone stands for. */
function instantOf(
  year: number,
  month: number,
  day: number,
  hour: number,
  minute: number,
  timeZone: string,
): number {
  const guess = Date.UTC(year, month - 1, day, hour, minute)
  const first = guess - offset(guess, timeZone)
  // Around a change of offset the first guess can be an hour off: check again.
  return guess - offset(first, timeZone)
}

/** The next `count` times the schedule fires strictly after `after`. */
export function nextRuns(schedule: Schedule, timeZone: string, after: Date, count = 3): Date[] {
  const runs: Date[] = []
  if (schedule.every === 'interval') {
    const step = intervalMinutes(schedule) * 60_000
    for (let index = 1; index <= count; index += 1) {
      runs.push(new Date(after.getTime() + step * index))
    }
    return runs
  }
  const [hour, minute] = (schedule.time ?? '00:00').split(':').map(Number) as [number, number]
  const start = wallClock(after.getTime(), timeZone)
  let day = Date.UTC(start.year, start.month - 1, start.day)
  for (let guard = 0; runs.length < count && guard < 400; guard += 1) {
    const date = new Date(day)
    const weekday = (date.getUTCDay() + 6) % 7
    const matches = schedule.every === 'daily' || WEEKDAYS[weekday] === schedule.weekday
    if (matches) {
      const candidate = instantOf(
        date.getUTCFullYear(),
        date.getUTCMonth() + 1,
        date.getUTCDate(),
        hour,
        minute,
        timeZone,
      )
      if (candidate > after.getTime()) runs.push(new Date(candidate))
    }
    day += 86_400_000
  }
  return runs
}

/** "Monday 18 November, 08:00", in the time zone of the schedule. */
export function formatRun(date: Date, timeZone: string, language: string): string {
  return new Intl.DateTimeFormat(language, {
    timeZone,
    weekday: 'long',
    day: 'numeric',
    month: 'long',
    hour: '2-digit',
    minute: '2-digit',
  }).format(date)
}
