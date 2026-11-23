import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { useLevels } from '@/api/hooks'
import type { Project, Workspace } from '@/api/hooks'
import { LevelTag } from '@/components/LevelTag'
import { PageIcon } from '@/features/pages/PageIcon'
import { pagePaths } from '@/features/pages/paths'
import { useWorkspaceDatabases } from './api'

/** The databases of a project, for its home: one link each, like its whiteboards. */
export function ProjectDatabases({
  workspace,
  project,
}: {
  workspace: Workspace
  project: Project
}) {
  const { t } = useTranslation('databases')
  const databases = useWorkspaceDatabases(workspace.id)
  const levels = useLevels(workspace.id)
  const showLevels = workspace.kind !== 'personal'
  const own = databases.data?.filter((database) => database.project_id === project.id) ?? []
  // Nothing to list while loading, after an error or in a project without databases.
  if (own.length === 0) return null

  return (
    <section aria-labelledby="project-databases" className="mt-10">
      <h2
        id="project-databases"
        className="mb-3 font-display text-xl leading-snug font-semibold tracking-heading"
      >
        {t('projectList.title')}
      </h2>
      <ul className="grid grid-cols-[repeat(auto-fill,minmax(13rem,1fr))] gap-2">
        {own.map((database) => {
          const level = showLevels
            ? levels.data?.find((item) => item.rank === database.level_rank)
            : undefined
          return (
            <li key={database.id}>
              <Link
                to={pagePaths.page(workspace.slug, project.slug, database.id)}
                className="press flex min-w-0 items-center gap-2 rounded-lg border border-border px-3 py-2.5 shadow-control transition-[border-color,box-shadow] duration-(--duration-fast) ease-out hover:border-border-strong hover:shadow-pop focus-visible:shadow-focus focus-visible:outline-none"
              >
                <PageIcon kind="database" icon={database.icon} className="text-fg-muted" />
                <span className="min-w-0 flex-1 truncate text-sm font-semibold">
                  {database.title || t('untitled')}
                </span>
                {level ? <LevelTag level={level} /> : null}
              </Link>
            </li>
          )
        })}
      </ul>
    </section>
  )
}
