import { useEffect } from 'react'
import { useTranslation } from 'react-i18next'
import { useMe } from '@/api/hooks'
import { SUPPORTED_LANGUAGES } from '@/i18n'
import type { Language } from '@/i18n'

/**
 * Applies the language saved in the account when it arrives or changes. A person who never
 * chose one keeps following their browser.
 */
export function useSyncLanguage(): void {
  const { i18n } = useTranslation()
  const saved = useMe().data?.user.language ?? null
  useEffect(() => {
    if (
      saved &&
      SUPPORTED_LANGUAGES.includes(saved as Language) &&
      saved !== i18n.resolvedLanguage
    ) {
      void i18n.changeLanguage(saved)
    }
  }, [saved, i18n])
}
