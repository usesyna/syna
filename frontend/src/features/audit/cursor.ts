import { isApiError } from '@/api/client'

/**
 * A cursor the server no longer reads (a tab left open across an upgrade): the list starts
 * again from its first page instead of showing an error.
 */
export function isStaleCursor(error: unknown): boolean {
  return isApiError(error) && error.code === 'audit.invalid_cursor'
}
