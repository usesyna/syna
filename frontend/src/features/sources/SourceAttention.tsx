import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import type { Project } from '@/api/hooks'
import { Tooltip } from '@/components/ui/Tooltip'
import { sourcePaths } from './paths'

/**
 * The quiet dot on a project's row in the sidebar while one of its sources is
 * failing or stopped: it opens the project's Sources tab, where the source and
 * what to do about it come first.
 */
export function SourceAttention({
  workspace,
  project,
}: {
  workspace: string
  project: Pick<Project, 'name' | 'slug'>
}) {
  const { t } = useTranslation('sources')
  return (
    <Tooltip content={t('attention.tooltip')} side="right">
      <Link
        to={sourcePaths.list(workspace, project.slug)}
        aria-label={t('attention.label', { name: project.name })}
        className="grid size-5 shrink-0 place-items-center rounded-xs focus-visible:shadow-focus focus-visible:outline-none"
      >
        <span aria-hidden className="size-1.5 rounded-full bg-danger" />
      </Link>
    </Tooltip>
  )
}
