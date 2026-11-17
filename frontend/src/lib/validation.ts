/** Light checks that match what the API accepts, so most mistakes are caught before sending. */

export const PASSWORD_MIN_LENGTH = 8

export function isEmail(value: string): boolean {
  return /^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(value.trim())
}

export function isStrongEnough(password: string): boolean {
  return password.length >= PASSWORD_MIN_LENGTH
}
