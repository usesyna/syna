import type { TFunction } from 'i18next'
import { ApiError } from '@/api/client'
import { errorMessage } from '@/api/errors'
import { importErrorMessage } from '@/features/imports/codes'
import i18n from '@/i18n'

type T = TFunction<'slackImport'>

const MISSING = '\u0000missing'

/** Why an import stopped, from the code its job left. */
export function stopReason(code: string | null, t: T): string {
  if (code?.startsWith('archive_') && code !== 'archive_gone') {
    // The words of the other imports, for what is wrong with any zip.
    return importErrorMessage(new ApiError(422, { code: `import.${code}` }))
  }
  const lookup = t as unknown as (key: string, options: object) => string
  return lookup(`reasons.${code}`, { defaultValue: t('reasons.unexpected') })
}

export function slackErrorMessage(error: unknown): string {
  if (error instanceof ApiError && error.code?.startsWith('slack_import.')) {
    const lookup = i18n.getFixedT(null, 'slackImport') as unknown as (
      key: string,
      options: object,
    ) => string
    const said = lookup(`reasons.${error.code.slice('slack_import.'.length)}`, {
      defaultValue: MISSING,
    })
    if (said !== MISSING) return said
  }
  return errorMessage(error)
}
