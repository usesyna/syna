import type { Connection } from './api'
import { hasCapability } from './api'

/**
 * Where a connection stands, in the words of the interface. It follows the
 * rules of the health sentence of the API, so the two never disagree; the API
 * sentence stays the source for what only it knows (why it was paused).
 */
export type HealthKind =
  'draft' | 'running' | 'stopped' | 'failing' | 'paused' | 'removing' | 'waiting' | 'live' | 'ok'

export function healthKind(connection: Connection): HealthKind {
  const { state, health } = connection
  if (state === 'draft') return 'draft'
  if (state === 'disabled') return 'removing'
  if (state === 'paused') return 'paused'
  if (state === 'error') return 'stopped'
  if (health.running) return 'running'
  if (health.consecutive_failures > 0) return 'failing'
  if (!hasCapability(connection, 'pull')) return 'live'
  if (health.last_success_at === null) return 'waiting'
  return 'ok'
}

export type HealthTone = 'neutral' | 'working' | 'success' | 'danger'

export const HEALTH_TONE: Record<HealthKind, HealthTone> = {
  draft: 'neutral',
  running: 'working',
  stopped: 'danger',
  failing: 'danger',
  paused: 'neutral',
  removing: 'neutral',
  waiting: 'working',
  live: 'success',
  ok: 'success',
}

/** Something a person has to do, as opposed to something that resolves on its own. */
export function needsAttention(connection: Connection): boolean {
  const kind = healthKind(connection)
  return kind === 'stopped' || kind === 'failing' || kind === 'draft'
}

/** Attention first, then drafts, then the rest by name. */
export function sortConnections(connections: Connection[]): Connection[] {
  const rank = (connection: Connection) => {
    const kind = healthKind(connection)
    if (kind === 'stopped' || kind === 'failing') return 0
    if (kind === 'draft') return 1
    return 2
  }
  return [...connections].sort(
    (a, b) => rank(a) - rank(b) || a.name.localeCompare(b.name, undefined, { numeric: true }),
  )
}

// What the API says of a pause asked by a person: nothing more to tell.
const MANUAL_PAUSE = new Set([
  'Paused: nothing is imported.',
  'Paused: nothing is imported until someone resumes it.',
])

/** The API's own words for a pause, when they say more than "paused". */
export function pauseReason(connection: Connection): string | null {
  if (connection.state !== 'paused') return null
  const sentence = connection.health.sentence
  return sentence && !MANUAL_PAUSE.has(sentence) ? sentence : null
}

/** What the person can do from the row or the header of a connection. */
export interface ConnectionAbilities {
  sync: boolean
  pause: boolean
  resume: boolean
  retry: boolean
  continueSetup: boolean
}

export function abilities(connection: Connection): ConnectionAbilities {
  const { state, health } = connection
  const pull = hasCapability(connection, 'pull')
  return {
    sync: state === 'active' && pull && !health.running,
    pause: state === 'active' || state === 'error',
    resume: state === 'paused',
    retry:
      (state === 'error' || (state === 'active' && health.consecutive_failures > 0)) &&
      !health.running,
    continueSetup: state === 'draft',
  }
}
