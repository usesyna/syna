import { FileText, FileUp } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { Button } from '@/components/ui/Button'
import { EmptyState } from '@/components/ui/EmptyState'
import { ProjectDatabases } from '@/features/databases/ProjectDatabases'
import { importPaths } from '@/features/imports/paths'
import { ProjectPages } from '@/features/pages/ProjectPages'
import { canEditIn } from '@/features/pages/roles'
import { ProjectBoards } from '@/features/whiteboards/ProjectBoards'
import { TopBarSlot, useCurrentWorkspace, usePageTitle } from '@/features/shell/WorkspaceContext'
import { creatableScopes } from '@/features/sources/access'
import { sourcePaths } from '@/features/sources/paths'
import { paths } from '@/lib/paths'
import { ProjectActivity } from './ProjectActivity'
import { useRecordProgress } from '@/features/home/progress'
import { useProjectScope } from './scope'

/** The Overview tab of a project: its pages and boards, and how content gets in. */
export function ProjectHomePage() {
  const { t } = useTranslation('projects')
  const { t: tImports } = useTranslation('imports')
  const workspace = useCurrentWorkspace()
  const project = useProjectScope()!
  usePageTitle(project.name)
  useRecordProgress(workspace.id, 'browsed')

  return (
    <div className="px-4 pt-6 pb-16 sm:px-8">
      <div className="max-w-200 [&>section:first-of-type]:mt-0">
        <h2 className="sr-only">{t('tabs.overview')}</h2>
        {canEditIn(project) ? (
          <TopBarSlot slot="actions">
            <Button asChild size="sm">
              <Link to={importPaths.start(workspace.slug, project.slug)}>
                <FileUp aria-hidden />
                {tImports('entry.button')}
              </Link>
            </Button>
          </TopBarSlot>
        ) : null}
        {project.is_default ? (
          <p className="mb-8 max-w-(--measure) text-fg-muted">{t('home.default')}</p>
        ) : null}

        <ProjectActivity
          key={project.id}
          projectId={project.id}
          projectSlug={project.slug}
          workspaceSlug={workspace.slug}
        />
        <ProjectPages
          workspace={workspace}
          project={project}
          empty={
            <EmptyState
              icon={FileText}
              titleAs="h3"
              title={t('home.emptyTitle')}
              description={t('home.emptyBody')}
              actions={
                <>
                  {canEditIn(project) ? (
                    <Button asChild>
                      <Link to={importPaths.start(workspace.slug, project.slug)}>
                        <FileUp aria-hidden />
                        {tImports('entry.emptyAction')}
                      </Link>
                    </Button>
                  ) : null}
                  {canEditIn(project) && creatableScopes(workspace).length > 0 ? (
                    <Button asChild>
                      <Link to={sourcePaths.catalogue(workspace.slug, project.slug)}>
                        {t('home.source')}
                      </Link>
                    </Button>
                  ) : null}
                  <Button asChild>
                    <Link to={paths.ask(workspace.slug)}>{t('home.ask')}</Link>
                  </Button>
                </>
              }
            />
          }
        />
        <ProjectDatabases workspace={workspace} project={project} />
        <ProjectBoards workspace={workspace} project={project} />
      </div>
    </div>
  )
}
