import { Archive, Lock, MessageCircle, ShieldCheck } from 'lucide-react'
import { useEffect } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, Outlet, useMatch, useParams } from 'react-router'
import { isAdminRole, useLevels, useProjects } from '@/api/hooks'
import { LevelTag } from '@/components/LevelTag'
import { LoadError } from '@/components/LoadError'
import { Button } from '@/components/ui/Button'
import { DotSeparator } from '@/components/ui/Citation'
import { iconSm } from '@/components/ui/icon'
import { Skeleton } from '@/components/ui/Skeleton'
import { ProjectIcon } from './ProjectIcon'
import { ProjectRename } from './ProjectRename'
import { rememberRecentProject } from '@/features/settings/shell/memory'
import { ProjectMenu } from '@/features/settings/trash/DeleteTenancy'
import { NotFoundPage } from '@/features/shell/NotFoundPage'
import { TopBarSlot, useCurrentWorkspace } from '@/features/shell/WorkspaceContext'
import { useSourcesTab } from '@/features/sources/scope'
import { paths } from '@/lib/paths'
import { ProjectRefusal, ProjectScopeContext, useRefusal } from './scope'
import { ScopeFrame } from './ScopeFrame'
import { NewInProject } from './NewInProject'
import { useProjectHome } from './home'
import { projectTabs } from './tabs'
import { useProjectSite } from '@/features/sites/api'
import { canEdit, canEditIn } from '@/features/pages/roles'

/** `p/:project`: the project's header and tabs, above its overview or one of its tools. */
export function ProjectLayout() {
  const { t } = useTranslation('projects')
  const { project: slug } = useParams()
  const workspace = useCurrentWorkspace()
  const isPersonal = workspace.kind === 'personal'
  const projects = useProjects(workspace.id)
  const levels = useLevels(isPersonal ? undefined : workspace.id)
  const onGraph = Boolean(useMatch('/w/:workspace/p/:project/graph'))
  const onMap = Boolean(useMatch('/w/:workspace/p/:project/databases'))
  const project = projects.data?.find((item) => item.slug === slug)
  const sources = useSourcesTab(workspace, project)
  const site = useProjectSite(canEdit(project?.role) ? project?.id : undefined)
  const home = useProjectHome(project?.id)
  // A tool's read refused: the project is not found until it is read again.
  const { refused, refuse } = useRefusal(projects)
  // Settings lists the projects used last first.
  useEffect(() => {
    if (project) rememberRecentProject(workspace.slug, project.slug)
  }, [project, workspace.slug])

  if (projects.isPending) return <HeaderSkeleton />
  if (refused) return <NotFoundPage />
  if (projects.isError) return <LoadError error={projects.error} onRetry={projects.refetch} />
  if (!project) return <NotFoundPage />

  const level = levels.data?.find((item) => item.rank === project.default_level_rank)
  // Only what differs from a project's defaults: private, facts held for review, the level.
  const notes = [
    project.archived ? (
      <span key="archived" className="inline-flex items-center gap-1">
        <Archive aria-hidden className={iconSm} />
        {t('home.archived')}
      </span>
    ) : null,
    !isPersonal && project.visibility === 'private' ? (
      <span key="private" className="inline-flex items-center gap-1">
        <Lock aria-hidden className={iconSm} />
        {t('home.private')}
      </span>
    ) : null,
    project.fact_review_mode === 'queue' ? (
      <span key="queue" className="inline-flex items-center gap-1">
        <ShieldCheck aria-hidden className={iconSm} />
        {t('home.queue')}
      </span>
    ) : null,
    level ? (
      <span key="level" className="inline-flex items-center">
        <span className="sr-only">{t('home.levelLabel')}</span>
        <LevelTag level={level} />
      </span>
    ) : null,
  ].filter((note) => note !== null)
  const meta = notes.length
    ? notes.flatMap((note, index) =>
        index === 0
          ? [note]
          : [<DotSeparator key={`dot-${index}`} className="max-sm:hidden" />, note],
      )
    : undefined

  return (
    <ProjectScopeContext.Provider value={project}>
      <TopBarSlot slot="actions">
        <Button asChild variant="ghost" size="sm">
          <Link to={`${paths.ask(workspace.slug)}?project=${encodeURIComponent(project.slug)}`}>
            <MessageCircle aria-hidden />
            <span className="max-sm:sr-only">{t('home.askAbout')}</span>
          </Link>
        </Button>
      </TopBarSlot>
      <ScopeFrame
        leading={<ProjectIcon project={project} />}
        title={project.name}
        titleAction={
          isAdminRole(project.role) ? (
            <div key={project.id} className="flex items-center gap-1">
              <ProjectRename project={project} />
              <ProjectMenu project={project} canDelete={workspace.role === 'owner'} />
            </div>
          ) : undefined
        }
        meta={meta}
        actions={
          canEditIn(project) ? (
            <NewInProject key={project.id} workspace={workspace} project={project} />
          ) : undefined
        }
        tabs={[
          ...(home.data ? (['home'] as const) : []),
          ...projectTabs(
            project,
            sources.shown,
            !!(site.data?.can_publish || site.data?.settings),
            !isPersonal,
          ),
        ]}
        sourcesAttention={sources.failing}
        sourcesSorting={sources.sorting}
        project={project}
        fill={onGraph || onMap}
      >
        <ProjectRefusal.Provider value={refuse}>
          <Outlet />
        </ProjectRefusal.Provider>
      </ScopeFrame>
    </ProjectScopeContext.Provider>
  )
}

/** The frame of a page with tabs while its subject loads. */
export function HeaderSkeleton() {
  const { t } = useTranslation()
  return (
    <div aria-busy className="grid gap-4 px-4 pt-4 sm:px-8 sm:pt-6">
      <span className="sr-only">{t('ui.loading')}</span>
      <div className="flex items-center gap-3">
        <Skeleton className="size-8 rounded-xs" />
        <Skeleton className="h-6 w-48" />
      </div>
      <Skeleton className="mt-2 h-8 w-full max-w-120" />
    </div>
  )
}
