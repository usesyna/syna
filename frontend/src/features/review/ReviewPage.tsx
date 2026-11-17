import { Inbox } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { Page } from '@/components/Page'
import { Button } from '@/components/ui/Button'
import { EmptyState } from '@/components/ui/EmptyState'
import { useCurrentWorkspace, usePageTitle } from '@/features/shell/WorkspaceContext'
import { paths } from '@/lib/paths'

export function ReviewPage() {
  const { t } = useTranslation('review')
  const workspace = useCurrentWorkspace()
  usePageTitle(t('title'))
  return (
    <Page title={t('title')} lead={t('lead')}>
      <EmptyState
        icon={Inbox}
        titleAs="h2"
        title={t('emptyTitle')}
        description={t('emptyBody')}
        actions={
          <>
            <Button asChild variant="primary">
              <Link to={paths.workspace(workspace.slug)}>{t('home')}</Link>
            </Button>
          </>
        }
        className="max-w-none rounded-lg border border-dashed border-border-strong p-6"
      />
    </Page>
  )
}
