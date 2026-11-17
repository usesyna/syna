import { Globe, Lock, MessageCircle, ShieldCheck, Sparkles } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { Link, Outlet, useMatch, useParams } from 'react-router'
import { useLevels, useProjects } from '@/api/hooks'
import { LevelTag } from '@/components/LevelTag'
import { LoadError } from '@/components/LoadError'
import { Avatar } from '@/components/ui/Avatar'
import { Button } from '@/components/ui/Button'
import { DotSeparator } from '@/components/ui/Citation'
import { iconSm } from '@/components/ui/icon'
import { Skeleton } from '@/components/ui/Skeleton'
import { NotFoundPage } from '@/features/shell/NotFoundPage'
import { useCurrentWorkspace } from '@/features/shell/WorkspaceContext'
import { paths } from '@/lib/paths'
import { ProjectScopeContext } from './scope'
import { ScopeFrame } from './ScopeFrame'
import { projectTabs } from './tabs'

/** `p/:project`: the project's header and tabs, above its overview or one of its tools. */
export function ProjectLayout() {
  const { t } = useTranslation('projects')
  const { project: slug } = useParams()
  const workspace = useCurrentWorkspace()
  const isPersonal = workspace.kind === 'personal'
  const projects = useProjects(workspace.id)
  const levels = useLevels(isPersonal ? undefined : workspace.id)
  const onGraph = Boolean(useMatch('/w/:workspace/p/:project/graph'))
  const project = projects.data?.find((item) => item.slug === slug)

  if (projects.isPending) return <HeaderSkeleton />
  if (projects.isError) return <LoadError error={projects.error} onRetry={projects.refetch} />
  if (!project) return <NotFoundPage />

  const level = levels.data?.find((item) => item.rank === project.default_level_rank)
  const meta = (
    <>
      {isPersonal ? null : (
        <>
          <span className="inline-flex items-center gap-1">
            {project.visibility === 'private' ? (
              <Lock aria-hidden className={iconSm} />
            ) : (
              <Globe aria-hidden className={iconSm} />
            )}
            {project.visibility === 'private' ? t('home.private') : t('home.everyone')}
          </span>
          <DotSeparator className="max-sm:hidden" />
        </>
      )}
      <span className="inline-flex items-center gap-1">
        {project.fact_review_mode === 'queue' ? (
          <ShieldCheck aria-hidden className={iconSm} />
        ) : (
          <Sparkles aria-hidden className={iconSm} />
        )}
        {project.fact_review_mode === 'queue' ? t('home.queue') : t('home.auto')}
      </span>
      {level ? (
        <>
          <DotSeparator className="max-sm:hidden" />
          <span className="sr-only">{t('home.levelLabel')}</span>
          <LevelTag level={level} />
        </>
      ) : null}
    </>
  )

  return (
    <ProjectScopeContext.Provider value={project}>
      <ScopeFrame
        leading={<Avatar name={project.name} shape="square" size="lg" decorative />}
        title={project.name}
        meta={meta}
        actions={
          <Button asChild variant="ghost" size="sm">
            <Link to={`${paths.ask(workspace.slug)}?project=${encodeURIComponent(project.slug)}`}>
              <MessageCircle aria-hidden />
              {t('home.askAbout')}
            </Link>
          </Button>
        }
        tabs={projectTabs(workspace, project)}
        project={project}
        fill={onGraph}
      >
        <Outlet />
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
