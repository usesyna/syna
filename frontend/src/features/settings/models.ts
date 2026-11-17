import type { Schemas } from '@/api/client'

export type TestProblem =
  | 'notConfigured'
  | 'noKey'
  | 'unreachable'
  | 'badKey'
  | 'forbiddenModel'
  | 'notFound'
  | 'rateLimited'
  | 'aboveCeiling'
  | 'other'

// The gateway reports test failures as an English sentence for administrators.
// Known ones get a translated explanation; the original stays visible under it.
const KNOWN_PROBLEMS: [fragment: string, problem: TestProblem][] = [
  ['has no API key', 'noKey'],
  ['No model is configured', 'notConfigured'],
  ['cannot be reached', 'unreachable'],
  ['rejected the API key', 'badKey'],
  ['not allowed to use this model', 'forbiddenModel'],
  ['does not exist', 'notFound'],
  ['limiting the rate', 'rateLimited'],
  ['ceiling', 'aboveCeiling'],
]

export function testProblem(error: string | null | undefined): TestProblem {
  if (!error) return 'other'
  return KNOWN_PROBLEMS.find(([fragment]) => error.includes(fragment))?.[1] ?? 'other'
}

type DayUsage = Schemas['DayUsage']

/** One entry per calendar day of the period, oldest first; days without calls are zero. */
export function fillDays(byDay: DayUsage[], since: string, today = new Date()): DayUsage[] {
  const known = new Map(byDay.map((day) => [day.day, day]))
  const start = new Date(since)
  const cursor = new Date(Date.UTC(start.getUTCFullYear(), start.getUTCMonth(), start.getUTCDate()))
  const end = Date.UTC(today.getUTCFullYear(), today.getUTCMonth(), today.getUTCDate())
  const days: DayUsage[] = []
  while (cursor.getTime() <= end) {
    const key = cursor.toISOString().slice(0, 10)
    days.push(
      known.get(key) ?? {
        day: key,
        calls: 0,
        input_tokens: 0,
        output_tokens: 0,
        cost_usd: 0,
        unpriced_calls: 0,
      },
    )
    cursor.setUTCDate(cursor.getUTCDate() + 1)
  }
  return days
}

/** A round top for an axis: 1, 2 or 5 times a power of ten, at least the value. */
export function niceMax(value: number): number {
  if (value <= 0) return 1
  const power = 10 ** Math.floor(Math.log10(value))
  for (const step of [1, 2, 5, 10]) {
    if (step * power >= value) return step * power
  }
  return 10 * power
}

/** A feature of the usage ledger as words, for the features Syna knows. */
export const FEATURE_KEYS: Record<string, 'answers' | 'modelTest'> = {
  'chat.answer': 'answers',
  'admin.model_test': 'modelTest',
}

/** "memory.extract_facts" → "Memory extract facts", for features without a translation. */
export function humanizeFeature(feature: string): string {
  const words = feature.replace(/[._]+/g, ' ').trim()
  return words.charAt(0).toUpperCase() + words.slice(1)
}
