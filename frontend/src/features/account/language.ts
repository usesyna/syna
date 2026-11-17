import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { api, unwrap } from '@/api/client'
import { errorMessage } from '@/api/errors'
import { queryKeys } from '@/api/hooks'
import type { Language } from '@/i18n'
import { useToast } from '@/lib/toast'

/** Speaks the language at once and saves it with the account, so it follows the person. */
export function useChooseLanguage() {
  const { t, i18n } = useTranslation('account')
  const queryClient = useQueryClient()
  const notify = useToast()
  const save = useMutation({
    mutationFn: (language: Language) =>
      unwrap(api.PATCH('/api/v1/auth/me', { body: { language } })),
    onSuccess: (me) => queryClient.setQueryData(queryKeys.me, me),
    onError: (error) =>
      notify({ tone: 'error', title: t('language.notSaved'), description: errorMessage(error) }),
  })
  return (language: Language) => {
    void i18n.changeLanguage(language)
    save.mutate(language)
  }
}
