import { useTranslation } from 'react-i18next'
import { useScopedTitle } from '@/features/projects/scope'

/** `p/:project/files`: every file of the project the reader can open. */
export function FilesPage() {
  const { t } = useTranslation('projects')
  useScopedTitle(t('tabs.files'))
  return <div className="px-4 pt-4 pb-24 sm:px-8 sm:pt-6" />
}
