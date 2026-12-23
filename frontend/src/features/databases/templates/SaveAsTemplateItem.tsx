import { useQueryClient } from '@tanstack/react-query'
import { LayoutTemplate } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { api, unwrap } from '@/api/client'
import { errorMessage } from '@/api/errors'
import { DropdownMenuItem } from '@/components/ui/DropdownMenu'
import { useToast } from '@/lib/toast'
import { invalidateDatabase } from '../api'

/** Keeps the page of a row, blocks and views included, as what new rows can start with. */
export function SaveAsTemplateItem({
  rowId,
  databaseId,
  title,
}: {
  rowId: string
  databaseId: string
  title: string
}) {
  const { t } = useTranslation('databases')
  const queryClient = useQueryClient()
  const notify = useToast()
  async function save() {
    const name = (title || t('untitled')).slice(0, 120)
    try {
      await unwrap(
        api.POST('/api/v1/database-rows/{row_id}/template', {
          params: { path: { row_id: rowId } },
          body: { name },
        }),
      )
      void invalidateDatabase(queryClient, databaseId)
      notify({ title: t('templates.saved', { name }), description: t('templates.savedFromRow') })
    } catch (error) {
      notify({
        tone: 'error',
        title: t('templates.saveFailed'),
        description: errorMessage(error),
      })
    }
  }
  return (
    <DropdownMenuItem icon={<LayoutTemplate aria-hidden />} onSelect={() => void save()}>
      {t('templates.fromRow')}
    </DropdownMenuItem>
  )
}
