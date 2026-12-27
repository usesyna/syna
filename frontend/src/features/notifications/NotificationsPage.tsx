import { useTranslation } from 'react-i18next'
import { Page } from '@/components/Page'
import { useCurrentWorkspace, usePageTitle } from '@/features/shell/WorkspaceContext'
import { PushOffer } from '@/features/app/PushOffer'
import { inApp } from '@/lib/server'
import { NotificationList } from './NotificationList'

/** The centre as a page, which is how a phone reaches it. */
export function NotificationsPage() {
  const { t } = useTranslation('notifications')
  const workspace = useCurrentWorkspace()
  usePageTitle(t('title'))
  return (
    <Page title={t('title')} lead={t('lead')} className="px-3 sm:px-10">
      {inApp ? <PushOffer /> : null}
      <NotificationList workspace={workspace} className="paper rounded-lg" showTitle={false} />
    </Page>
  )
}
