/*
 * Time for scheduled messages. People pick a moment on the wall clock of their
 * workspace ("tomorrow at 9:00 in Rome"); the API wants an instant. These helpers
 * convert both ways with Intl alone, so daylight saving is the browser's business.
 */

export interface Parts {
  year: number
  month: number
  day: number
  hour: number
  minute: number
  /** 0 is Sunday. */
  weekday: number
}

const WEEKDAYS = ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat']

/** The wall clock of an instant in a time zone. */
export function zonedParts(date: Date, zone: string): Parts {
  const parts = new Intl.DateTimeFormat('en-US', {
    timeZone: zone,
    hourCycle: 'h23',
    year: 'numeric',
    month: 'numeric',
    day: 'numeric',
    hour: 'numeric',
    minute: 'numeric',
    weekday: 'short',
  }).formatToParts(date)
  const get = (type: string) => parts.find((part) => part.type === type)?.value ?? ''
  return {
    year: Number(get('year')),
    month: Number(get('month')),
    day: Number(get('day')),
    hour: Number(get('hour')) % 24,
    minute: Number(get('minute')),
    weekday: WEEKDAYS.indexOf(get('weekday')),
  }
}

function offsetMs(date: Date, zone: string): number {
  const p = zonedParts(date, zone)
  const asUtc = Date.UTC(p.year, p.month - 1, p.day, p.hour, p.minute)
  return asUtc - Math.floor(date.getTime() / 60_000) * 60_000
}

/** The instant at which the wall clock of `zone` reads this date and time. */
export function instantFrom(
  wall: Pick<Parts, 'year' | 'month' | 'day' | 'hour' | 'minute'>,
  zone: string,
): Date {
  const guess = Date.UTC(wall.year, wall.month - 1, wall.day, wall.hour, wall.minute)
  const first = offsetMs(new Date(guess), zone)
  let instant = guess - first
  const second = offsetMs(new Date(instant), zone)
  if (second !== first) instant = guess - second
  return new Date(instant)
}

/** `2026-11-18` and `09:00`, as the date and time fields of a form want them. */
export function toFields(date: Date, zone: string): { date: string; time: string } {
  const p = zonedParts(date, zone)
  const two = (value: number) => String(value).padStart(2, '0')
  return {
    date: `${p.year}-${two(p.month)}-${two(p.day)}`,
    time: `${two(p.hour)}:${two(p.minute)}`,
  }
}

/** The instant a date and a time field name, on the wall clock of `zone`; null while incomplete. */
export function fromFields(dateValue: string, timeValue: string, zone: string): Date | null {
  const day = /^(\d{4})-(\d{2})-(\d{2})$/.exec(dateValue)
  const clock = /^(\d{2}):(\d{2})$/.exec(timeValue)
  if (!day || !clock) return null
  return instantFrom(
    {
      year: Number(day[1]),
      month: Number(day[2]),
      day: Number(day[3]),
      hour: Number(clock[1]),
      minute: Number(clock[2]),
    },
    zone,
  )
}

export type PresetId = 'in30' | 'in3h' | 'tomorrow' | 'monday'

export interface Preset {
  id: PresetId
  at: Date
}

/** Sensible moments to send later, all in the future: half an hour, three hours, tomorrow at 9, Monday at 9. */
export function presets(now: Date, zone: string): Preset[] {
  const today = zonedParts(now, zone)
  const nineOn = (daysAhead: number) => {
    const noon = new Date(
      instantFrom({ ...today, hour: 12, minute: 0 }, zone).getTime() + daysAhead * 86_400_000,
    )
    const day = zonedParts(noon, zone)
    return instantFrom({ ...day, hour: 9, minute: 0 }, zone)
  }
  const list: Preset[] = [
    { id: 'in30', at: new Date(now.getTime() + 30 * 60_000) },
    { id: 'in3h', at: new Date(now.getTime() + 3 * 3_600_000) },
    { id: 'tomorrow', at: nineOn(1) },
  ]
  // Monday only when tomorrow is not already Monday.
  const untilMonday = (8 - today.weekday) % 7 || 7
  if (untilMonday > 1) list.push({ id: 'monday', at: nineOn(untilMonday) })
  return list.filter((preset) => preset.at.getTime() > now.getTime())
}

/** Earliest moment the picker accepts: a minute from now. */
export function earliest(now: Date): Date {
  return new Date(now.getTime() + 60_000)
}

/** "Wed 18 Nov, 09:00": a moment on the wall clock of a zone, in the person's language. */
export function formatMoment(date: Date, zone: string, language: string, now = new Date()): string {
  const sameYear = zonedParts(date, zone).year === zonedParts(now, zone).year
  return new Intl.DateTimeFormat(language, {
    timeZone: zone,
    weekday: 'short',
    day: 'numeric',
    month: 'short',
    year: sameYear ? undefined : 'numeric',
    hour: '2-digit',
    minute: '2-digit',
  }).format(date)
}

/** The zone of the browser, for when the workspace's is not known. */
export function browserZone(): string {
  try {
    return Intl.DateTimeFormat().resolvedOptions().timeZone || 'UTC'
  } catch {
    return 'UTC'
  }
}
