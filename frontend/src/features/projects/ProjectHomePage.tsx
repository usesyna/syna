import {
  FileText,
  FileUp,
  Globe,
  Lock,
  MessageCircle,
  Settings,
  ShieldCheck,
  Sparkles,
} from 'lucide-react'
import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useParams } from 'react-router'
import { isAdminRole, useLevels, useProjects } from '@/api/hooks'
import { LevelTag } from '@/components/LevelTag'
import { LoadError } from '@/components/LoadError'
import { Page } from '@/components/Page'
import { Button } from '@/components/ui/Button'
import { EmptyState } from '@/components/ui/EmptyState'
import { Skeleton } from '@/components/ui/Skeleton'
import { importPaths } from '@/features/imports/paths'
import { ProjectPages } from '@/features/pages/ProjectPages'
import { ShowProjectInGraph } from '@/features/graph/ShowInGraph'
import { canEditIn } from '@/features/pages/roles'
import { ProjectBoards } from '@/features/whiteboards/ProjectBoards'
import { NotFoundPage } from '@/features/shell/NotFoundPage'
import { useCurrentWorkspace, usePageTitle } from '@/features/shell/WorkspaceContext'
import { paths } from '@/lib/paths'

export function ProjectHomePage() {
  const { t } = useTranslation('projects')
  const { t: tImports } = useTranslation('imports')
  const { project: slug } = useParams()
  const workspace = useCurrentWorkspace()
  const projects = useProjects(workspace.id)
  const levels = useLevels(workspace.id)
  const project = projects.data?.find((item) => item.slug === slug)
  usePageTitle(project?.name ?? '')

  if (projects.isPending) return <ProjectSkeleton />
  if (projects.isError) return <LoadError error={projects.error} onRetry={projects.refetch} />
  if (!project) return <NotFoundPage />

  const isPersonal = workspace.kind === 'personal'
  const level = levels.data?.find((item) => item.rank === project.default_level_rank)

  return (
    <Page
      eyebrow={<span>{t('home.eyebrow')}</span>}
      title={project.name}
      lead={project.is_default ? t('home.default') : undefined}
      actions={
        <>
          <Button asChild variant="ghost">
            <Link to={`${paths.ask(workspace.slug)}?project=${encodeURIComponent(project.slug)}`}>
              <MessageCircle aria-hidden />
              {t('home.askAbout')}
            </Link>
          </Button>
          {canEditIn(project) ? (
            <Button asChild>
              <Link to={importPaths.start(workspace.slug, project.slug)}>
                <FileUp aria-hidden />
                {tImports('entry.button')}
              </Link>
            </Button>
          ) : null}
          <ShowProjectInGraph projectId={project.id} />
          {!isPersonal && isAdminRole(project.role) ? (
            <Button asChild>
              <Link to={paths.projectSettings(workspace.slug, project.slug)}>
                <Settings aria-hidden />
                {t('home.settings')}
              </Link>
            </Button>
          ) : null}
        </>
      }
    >
      <dl className="grid gap-x-8 gap-y-4 border-y border-border py-4 text-sm sm:grid-cols-3">
        {isPersonal ? null : (
          <>
            <Fact label={t('home.visibilityLabel')}>
              {project.visibility === 'private' ? (
                <>
                  <Lock aria-hidden className="text-fg-subtle" />
                  {t('home.private')}
                </>
              ) : (
                <>
                  <Globe aria-hidden className="text-fg-subtle" />
                  {t('home.everyone')}
                </>
              )}
            </Fact>
            <Fact label={t('home.levelLabel')}>
              {level ? <LevelTag level={level} /> : <Skeleton className="w-20" />}
            </Fact>
          </>
        )}
        <Fact label={t('home.reviewLabel')}>
          {project.fact_review_mode === 'queue' ? (
            <>
              <ShieldCheck aria-hidden className="text-fg-subtle" />
              {t('home.queue')}
            </>
          ) : (
            <>
              <Sparkles aria-hidden className="text-fg-subtle" />
              {t('home.auto')}
            </>
          )}
        </Fact>
      </dl>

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
                  <Button asChild variant="primary">
                    <Link to={importPaths.start(workspace.slug, project.slug)}>
                      <FileUp aria-hidden />
                      {tImports('entry.emptyAction')}
                    </Link>
                  </Button>
                ) : null}
                <Button asChild>
                  <Link to={paths.sources(workspace.slug)}>{t('home.source')}</Link>
                </Button>
                <Button asChild>
                  <Link to={paths.ask(workspace.slug)}>{t('home.ask')}</Link>
                </Button>
              </>
            }
          />
        }
      />
      <ProjectBoards workspace={workspace} project={project} />
    </Page>
  )
}

function Fact({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="grid gap-1">
      <dt className="text-xs font-semibold text-fg-subtle">{label}</dt>
      <dd className="flex items-center gap-1.5 font-medium">{children}</dd>
    </div>
  )
}

function ProjectSkeleton() {
  const { t } = useTranslation()
  return (
    <div aria-busy className="mx-auto grid w-full max-w-200 gap-4 px-5 pt-12 sm:px-10">
      <span className="sr-only">{t('ui.loading')}</span>
      <Skeleton className="w-16" />
      <Skeleton className="h-7 w-1/2" />
      <Skeleton className="mt-6 w-full" />
    </div>
  )
}
