import { useTranslation } from 'react-i18next'
import { useParams } from 'react-router'
import { Page } from '@/components/Page'
import { usePageTitle } from '@/features/shell/WorkspaceContext'
import { ReportCard } from './ReportCard'

/** /w/:workspace/reports/:reportId, where its notification and its e-mail lead. */
export function ReportPage() {
  const { t } = useTranslation('reports')
  const { reportId = '' } = useParams()
  usePageTitle(t('card.title'))
  return (
    <Page title={t('card.title')}>
      <ReportCard key={reportId} id={reportId} />
    </Page>
  )
}
