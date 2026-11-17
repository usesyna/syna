export const MIN_DAYS = 1
export const MAX_DAYS = 3650

/** The number of days typed, when it is a whole number the workspace accepts. */
export function validDays(text: string): number | null {
  if (!/^\d+$/.test(text.trim())) return null
  const days = Number(text)
  return days >= MIN_DAYS && days <= MAX_DAYS ? days : null
}
