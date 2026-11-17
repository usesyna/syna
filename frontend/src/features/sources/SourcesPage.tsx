import { Plug } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { useDefaultProject } from '@/api/hooks'
import { Page } from '@/components/Page'
import { Button } from '@/components/ui/Button'
import { EmptyState } from '@/components/ui/EmptyState'
import { useCurrentWorkspace, usePageTitle } from '@/features/shell/WorkspaceContext'
import { paths } from '@/lib/paths'

export function SourcesPage() {
  const { t } = useTranslation('sources')
  const workspace = useCurrentWorkspace()
  const project = useDefaultProject(workspace.id)
  usePageTitle(t('title'))
  return (
    <Page title={t('title')} lead={t('lead')}>
      <EmptyState
        icon={Plug}
        titleAs="h2"
        title={t('emptyTitle')}
        description={t('emptyBody')}
        actions={
          <>
            {project ? (
              <Button asChild variant="primary">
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
