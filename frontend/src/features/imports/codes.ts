import type { TFunction } from 'i18next'
import { ApiError } from '@/api/client'
import { errorMessage } from '@/api/errors'
import i18n from '@/i18n'

/** Every stable code the imports of the API answer with, and the values it may state. */
export const IMPORT_CODES = [
  'import.not_found',
  'import.parent_not_found',
  'import.parent_not_doc',
  'import.level_below_parent',
  'import.target_locked',
  'import.already_started',
  'import.archive_gone',
  'import.cannot_cancel',
  'import.cannot_undo',
  'import.pages_unreachable',
  'import.archive_not_zip',
  'import.archive_too_many_files',
  'import.archive_index_too_large',
  'import.archive_too_large',
  'import.archive_suspicious',
  'import.stored_too_large',
] as const

const MISSING = '\u0000missing'

/**
 * What went wrong with an import, in the language of the interface: its code
 * and the values it states (days, limits) make the sentence. A code this app
 * does not know yet falls back to the server's sentence, then to the generic
 * one for the status.
 */
export function importErrorMessage(
  error: unknown,
  t: TFunction<'imports'> = i18n.getFixedT(null, 'imports') as TFunction<'imports'>,
): string {
  if (error instanceof ApiError && error.code?.startsWith('import.')) {
    const params: Record<string, string | number> = {}
    for (const [key, value] of Object.entries(error.params)) {
      if (typeof value === 'string' || typeof value === 'number') params[key] = value
    }
    // The days of an undo window are said as a count, so that one day and 30 days read right.
    if (typeof params.days === 'number') params.count = params.days
    const lookup = t as unknown as (key: string, options: object) => string
    const said = lookup(`codes.${error.code}`, { ...params, defaultValue: MISSING })
    if (said !== MISSING) return said
  }
  return errorMessage(error)
}
