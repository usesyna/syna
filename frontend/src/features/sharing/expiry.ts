/** How long a public link lasts: for good, a few days, or until a chosen day. */
export const EXPIRY_CHOICES = ['never', '1', '7', '30', 'date'] as const
export type ExpiryChoice = (typeof EXPIRY_CHOICES)[number]

const DAY_MS = 86_400_000

/**
 * The expiry to send for a choice: null for none, the end of the chosen day
 * (local time) for a date, or undefined while that date is missing or past.
 */
export function expiryFrom(
  choice: ExpiryChoice,
  date: string,
  now = Date.now(),
): string | null | undefined {
  if (choice === 'never') return null
  if (choice !== 'date') return new Date(now + Number(choice) * DAY_MS).toISOString()
  if (!/^\d{4}-\d{2}-\d{2}$/.test(date)) return undefined
  const end = new Date(`${date}T23:59:59`)
  if (Number.isNaN(end.getTime()) || end.getTime() <= now) return undefined
  return end.toISOString()
}

/** The choice that shows an existing expiry. */
export function expiryChoiceOf(expiresAt: string | null): ExpiryChoice {
  return expiresAt ? 'date' : 'never'
}
