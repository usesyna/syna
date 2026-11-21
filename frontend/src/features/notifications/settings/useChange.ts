import { useTranslation } from 'react-i18next'
import { errorMessage } from '@/api/errors'
import { useToast } from '@/lib/toast'
import { useUpdateSettings } from '../api'
import type { SettingsChange } from '../api'

/** Saves a change of the settings at once; a refusal is said in a toast and the control goes back. */
export function useSave(options?: { optimistic?: boolean }) {
  const { t } = useTranslation('notifications')
  const notify = useToast()
  const update = useUpdateSettings(options)
  return {
    pending: update.isPending,
    save: (change: SettingsChange) =>
      update.mutate(change, {
        onError: (error) =>
          notify({
            tone: 'error',
            title: t('settings.saveFailed'),
            description: errorMessage(error),
          }),
      }),
  }
}
