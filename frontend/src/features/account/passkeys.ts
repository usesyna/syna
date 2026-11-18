import { useQuery } from '@tanstack/react-query'
import type { TFunction } from 'i18next'
import { api, isApiError, unwrap } from '@/api/client'
import type { Schemas } from '@/api/client'
import { errorMessage } from '@/api/errors'
import { deviceLabel, passkeyFailure } from '@/lib/webauthn'

export type Passkey = Schemas['PasskeyOut']

export const passkeyKeys = { list: ['passkeys'] as const }

/** The passkeys of the signed-in person, oldest first. */
export function usePasskeys() {
  return useQuery({
    queryKey: passkeyKeys.list,
    queryFn: () => unwrap(api.GET('/api/v1/auth/passkeys')),
  })
}

/** What to call a passkey made in this browser until the person names it. */
export function defaultPasskeyName(fallback: string, userAgent = navigator.userAgent): string {
  return deviceLabel(userAgent) ?? fallback
}

/**
 * What went wrong while adding or removing a passkey, in the person's language: the refusals
 * of the browser, the ones of the API that only passkeys have, then everything else.
 */
export function passkeyErrorMessage(error: unknown, t: TFunction<'account'>): string {
  const failure = passkeyFailure(error)
  if (failure) return t(`passkeys.addDialog.${failure}`)
  if (isApiError(error)) {
    if (error.code === 'passkey.registration_expired') return t('passkeys.addDialog.expired')
    if (error.code === 'passkey.registration_refused') return t('passkeys.addDialog.refused')
    if (error.code === 'passkey.code_required') return t('passkeys.code')
    if (error.code === 'passkey.password_required') return t('passkeys.needsPassword')
    if (error.code === 'passkey.limit_reached') {
      return t('passkeys.full', { limit: Number(error.params.limit) })
    }
  }
  return errorMessage(error)
}
