import type { MyStatus, UserStatus } from './api'

export interface MenuState {
  /** How the person shows: active, or away because they said so. */
  presence: 'active' | 'away'
  /** The status still shown, or null once it has cleared. */
  status: UserStatus | null
  /** When the pause of notifications ends, while it runs. */
  pausedUntil: Date | null
}

/** What the user menu shows for the person's own status at `now`. */
export function menuState(shown: MyStatus | null | undefined, now: Date): MenuState {
  const status = shown?.status ?? null
  const expired = status?.expires_at ? Date.parse(status.expires_at) <= now.getTime() : false
  const paused = shown?.notifications_paused_until
    ? new Date(shown.notifications_paused_until)
    : null
  return {
    presence: shown?.away ? 'away' : 'active',
    status: expired ? null : status,
    pausedUntil: paused && paused.getTime() > now.getTime() ? paused : null,
  }
}
