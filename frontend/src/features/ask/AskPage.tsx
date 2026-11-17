import { MessageCircle } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { useDefaultProject } from '@/api/hooks'
import { Page } from '@/components/Page'
import { Button } from '@/components/ui/Button'
import { EmptyState } from '@/components/ui/EmptyState'
import { useCurrentWorkspace, usePageTitle } from '@/features/shell/WorkspaceContext'
import { paths } from '@/lib/paths'

export function AskPage() {
  const { t } = useTranslation('ask')
  const workspace = useCurrentWorkspace()
  const project = useDefaultProject(workspace.id)
  usePageTitle(t('title'))
  return (
    <Page title={t('title')} lead={t('lead')}>
      <EmptyState
        icon={MessageCircle}
        titleAs="h2"
        title={t('emptyTitle')}
        description={t('emptyBody')}
        actions={
          <>
            <Button asChild variant="primary">
              <Link to={paths.sources(workspace.slug)}>{t('source')}</Link>
            </Button>
            {project ? (
              <Button asChild variant="secondary">
                <Link to={paths.project(workspace.slug, project.slug)}>{t('page')}</Link>
              </Button>
            ) : null}
          </>
        }
        className="max-w-none rounded-lg border border-dashed border-border-strong p-6"
      />
    </Page>
  )
}
