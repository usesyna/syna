import { useTranslation } from 'react-i18next'
import { useParams } from 'react-router'
import { Page } from '@/components/Page'
import { useCurrentWorkspace, usePageTitle } from '@/features/shell/WorkspaceContext'
import { RequestCard } from './RequestCard'

/** /w/:workspace/requests/:requestId, where its notification and its e-mail lead. */
export function RequestPage() {
  const { t } = useTranslation('accessRequests')
  const { requestId = '' } = useParams()
  const workspace = useCurrentWorkspace()
  usePageTitle(t('title'))
  return (
    <Page title={t('title')}>
      <RequestCard key={requestId} id={requestId} workspace={workspace} />
    </Page>
  )
}
