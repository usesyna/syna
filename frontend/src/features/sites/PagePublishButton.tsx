import { Globe } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import type { Project } from '@/api/hooks'
import { Button } from '@/components/ui/Button'
import { paths } from '@/lib/paths'
import { useProjectSite } from './api'

export function PagePublishButton({
  project,
  workspace,
  pageId,
}: {
  project: Project
  workspace: string
  pageId: string
}) {
  const { t } = useTranslation('sites')
  const site = useProjectSite(project.id)
  if (!site.data?.can_publish) return null
  return (
    <Button asChild variant="ghost" size="sm">
      <Link to={`${paths.projectTab(workspace, project.slug, 'site')}?page=${pageId}`}>
        <Globe aria-hidden />
        <span className="max-lg:sr-only">{t('publishAsSite')}</span>
      </Link>
    </Button>
  )
}
