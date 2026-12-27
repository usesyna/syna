import { useMutation } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { appErrorCode, servers } from '@/lib/server'
import { refusalOf, serverName } from './model'

class Refused extends Error {}

/** Signs in to a server from the browser of the system; the app then opens it. */
export function useAppSignIn() {
  const { t } = useTranslation('app')
  const signIn = useMutation({
    mutationFn: async (address: string) => {
      const { url, contract } = await servers().look({ url: address })
      const refusal = refusalOf(contract)
      if (refusal) throw new Refused(t(`blocked.${refusal}Body`, { server: serverName(url) }))
      await servers().signIn({ url })
      // Another server opens in a view of its own; the same one starts again here.
      window.location.replace('/')
    },
  })
  const { error } = signIn
  const code = appErrorCode(error)
  const failure =
    !error || code === 'cancelled'
      ? null
      : error instanceof Refused
        ? error.message
        : code === 'not_syna'
          ? t('errors.notSyna')
          : code === 'unreachable'
            ? t('errors.unreachable')
            : t('errors.failed')
  return { ...signIn, failure }
}
