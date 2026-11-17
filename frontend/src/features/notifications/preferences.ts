import type { Settings, SettingsChange } from './api'

/** How long an unread notification waits before an e-mail is sent, in minutes. */
export const DELAY_CHOICES = [5, 15, 30, 60, 180] as const

/** The choices for the e-mail delay, with the person's own value kept when it is unusual. */
export function delayChoices(current: number): number[] {
  const choices: number[] = [...DELAY_CHOICES]
  if (!choices.includes(current)) choices.push(current)
  return choices.sort((a, b) => a - b)
}

export const DEFAULT_QUIET = { from: '22:00', until: '08:00' } as const

/** The server answers `22:00:00`; a time field wants `22:00`. */
export function toClock(value: string | null | undefined): string {
  return value ? value.slice(0, 5) : ''
}

const CLOCK = /^([01]\d|2[0-3]):[0-5]\d$/

export type QuietProblem = 'incomplete' | 'same' | 'invalid'

/** What the quiet hours form can be saved as: both ends, or neither. */
export function quietChange(
  from: string,
  until: string,
): { change: SettingsChange } | { problem: QuietProblem } {
  if (!from && !until) return { change: { quiet_from: null, quiet_until: null } }
  if (!from || !until) return { problem: 'incomplete' }
  if (!CLOCK.test(from) || !CLOCK.test(until)) return { problem: 'invalid' }
  if (from === until) return { problem: 'same' }
  return { change: { quiet_from: from, quiet_until: until } }
}

/** Whether the quiet hours run past midnight, such as 22:00 to 08:00. */
export function overnight(from: string, until: string): boolean {
  return Boolean(from && until && until < from)
}

export interface PausePreset {
  id: 'hour' | 'tomorrow' | 'week'
  until: Date
}

/** Where the pause can end: in an hour, tomorrow at 9, in a week at 9. */
export function pausePresets(now: Date): PausePreset[] {
  const at9 = (days: number) => {
    const date = new Date(now)
    date.setDate(date.getDate() + days)
    date.setHours(9, 0, 0, 0)
    return date
  }
  return [
    { id: 'hour', until: new Date(now.getTime() + 60 * 60_000) },
    { id: 'tomorrow', until: at9(1) },
    { id: 'week', until: at9(7) },
  ]
}

/** The pause that still runs, or null once it is over. */
export function activePause(settings: Pick<Settings, 'paused_until'>, now: Date): Date | null {
  if (!settings.paused_until) return null
  const until = new Date(settings.paused_until)
  return until.getTime() > now.getTime() ? until : null
}

/** The time zones a browser knows, with the person's own first. */
export function timeZones(current: string): string[] {
  let all: string[]
  try {
    all = Intl.supportedValuesOf('timeZone')
  } catch {
    all = []
  }
  return all.includes(current) ? all : [current, ...all]
}
