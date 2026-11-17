import { useEffect, useRef } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useParams, useSearchParams } from 'react-router'
import { ArrowLeft, Lock } from 'lucide-react'
import { isApiError } from '@/api/client'
import { useProjects } from '@/api/hooks'
import type { Project, Workspace } from '@/api/hooks'
import { LoadError } from '@/components/LoadError'
import { EmptyState } from '@/components/ui/EmptyState'
import { Skeleton } from '@/components/ui/Skeleton'
import { canEditIn } from '@/features/pages/roles'
import { NotFoundPage } from '@/features/shell/NotFoundPage'
import { useCurrentWorkspace, usePageTitle } from '@/features/shell/WorkspaceContext'
import { paths } from '@/lib/paths'
import { isRunning, useImport } from './api'
import type { Import, ImportFormat } from './api'
import { follow, unfollow } from './following'
import { ImportHistory } from './History'
import { ProgressStep } from './ProgressStep'
import { ReportStep } from './ReportStep'
import { ReviewStep } from './ReviewStep'
import { SourceStep } from './SourceStep'
import { Stepper } from './Stepper'
import type { Step } from './Stepper'

/** The project in the address, once it is loaded and the person may import into it. */
function useImportProject() {
  const { project: slug } = useParams()
  const workspace = useCurrentWorkspace()
  const projects = useProjects(workspace.id)
  return { workspace, projects, project: projects.data?.find((item) => item.slug === slug) }
}

/**
 * The frame of every step: the way back, the title of the step and where it
 * stands among the four. When the step changes, focus moves to its title, so
 * a screen reader hears where the import is now.
 */
function Frame({
  workspace,
  project,
  step,
  title,
  lead,
  children,
}: {
  workspace: Workspace
  project: Project
  step: Step
  title: string
  lead?: string
  children: React.ReactNode
}) {
  const { t } = useTranslation('imports')
  const heading = useRef<HTMLHeadingElement>(null)
  const shown = useRef<Step | null>(null)

  useEffect(() => {
    // Not on the first step of a fresh visit: there the page has just opened.
    if (shown.current !== step && (shown.current !== null || step !== 'source')) {
      heading.current?.focus({ preventScroll: true })
    }
    shown.current = step
  }, [step])

  return (
    <div className="mx-auto w-full max-w-200 px-5 pt-6 pb-16 sm:px-10 sm:pt-8">
      <header>
        <Link
          to={paths.project(workspace.slug, project.slug)}
          className="-ml-1.5 inline-flex h-6.5 items-center gap-1 rounded-sm px-1.5 text-sm text-fg-subtle transition-colors duration-(--duration-fast) ease-out hover:bg-subtle hover:text-fg focus-visible:shadow-focus focus-visible:outline-none"
        >
          <ArrowLeft aria-hidden className="size-3.5" />
          {t('back', { project: project.name })}
        </Link>
        <h1
          ref={heading}
          tabIndex={-1}
          className="mt-2 font-display text-3xl leading-tight font-bold tracking-display text-balance outline-none"
        >
          {title}
        </h1>
        {lead ? <p className="mt-2 max-w-(--measure) text-fg-muted">{lead}</p> : null}
      </header>
      <div className="mt-6 mb-8 border-b border-border pb-4">
        <Stepper current={step} />
      </div>
      {children}
    </div>
  )
}

function ImportSkeleton() {
  const { t } = useTranslation()
  return (
    <div aria-busy className="mx-auto grid w-full max-w-200 gap-4 px-5 pt-12 sm:px-10">
      <span className="sr-only">{t('ui.loading')}</span>
      <Skeleton className="w-16" />
      <Skeleton className="h-7 w-1/2" />
      <Skeleton className="mt-6 w-full" />
      <Skeleton className="w-2/3" />
    </div>
  )
}

function Guard({
  state,
  children,
}: {
  state: ReturnType<typeof useImportProject>
  children: (project: Project, workspace: Workspace) => React.ReactNode
}) {
  const { t } = useTranslation('imports')
  const { workspace, projects, project } = state
  if (projects.isPending) return <ImportSkeleton />
  if (projects.isError) return <LoadError error={projects.error} onRetry={projects.refetch} />
  if (!project) return <NotFoundPage />
  if (!canEditIn(project)) {
    return (
      <div className="p-6 sm:p-10">
        <EmptyState
          icon={Lock}
          titleAs="h2"
          title={t('viewer.title')}
          description={t('viewer.body', { project: project.name })}
        />
      </div>
    )
  }
  return children(project, workspace)
}

/** /w/:workspace/p/:project/import: where to start an import, and the ones made before. */
export function ImportStartPage() {
  const { t } = useTranslation('imports')
  const state = useImportProject()
  const [params] = useSearchParams()
  usePageTitle(
    state.project
      ? { label: state.project.name, href: paths.project(state.workspace.slug, state.project.slug) }
      : '',
    t('title'),
  )
  const source: ImportFormat = params.get('source') === 'obsidian' ? 'obsidian' : 'notion'
  return (
    <Guard state={state}>
      {(project, workspace) => (
        <Frame
          workspace={workspace}
          project={project}
          step="source"
          title={t('title')}
          lead={t('lead', { project: project.name })}
        >
          <div className="grid gap-12">
            <SourceStep
              // A change of the address (another source from the palette) starts afresh.
              key={`${source}-${params.get('parent') ?? ''}`}
              workspaceSlug={workspace.slug}
              project={project}
              initialSource={source}
              parentPageId={params.get('parent')}
            />
            <ImportHistory workspaceSlug={workspace.slug} project={project} />
          </div>
        </Frame>
      )}
    </Guard>
  )
}

/** /w/:workspace/p/:project/import/:importId: review, progress or report, by where the import is. */
export function ImportRunPage() {
  const { t } = useTranslation('imports')
  const { importId } = useParams()
  const state = useImportProject()
  const query = useImport(importId)
  usePageTitle(
    state.project
      ? { label: state.project.name, href: paths.project(state.workspace.slug, state.project.slug) }
      : '',
    t('title'),
  )
  const row = query.data

  // Opening an import that runs follows it, so the dock keeps it in sight afterwards.
  useEffect(() => {
    if (!row || !state.project || !isRunning(row.state)) return
    follow({
      id: row.id,
      workspaceSlug: state.workspace.slug,
      projectSlug: state.project.slug,
      projectName: state.project.name,
      fileName: row.file_name,
      format: row.format,
    })
  }, [row, state.project, state.workspace.slug])

  // Reading the end of an import here is seeing it: the dock lets go.
  useEffect(() => {
    if (row && !isRunning(row.state)) unfollow(row.id)
  }, [row])

  return (
    <Guard state={state}>
      {(project, workspace) => {
        if (query.isPending) return <ImportSkeleton />
        if (query.isError) {
          return isApiError(query.error, 404) ? (
            <NotFoundPage />
          ) : (
            <LoadError error={query.error} onRetry={() => void query.refetch()} />
          )
        }
        const current = query.data
        const { step, title, lead } = describe(current, t)
        return (
          <Frame workspace={workspace} project={project} step={step} title={title} lead={lead}>
            {current.state === 'analyzed' ? (
              <ReviewStep row={current} workspace={workspace} project={project} />
            ) : isRunning(current.state) ? (
              <ProgressStep row={current} workspaceSlug={workspace.slug} project={project} />
            ) : (
              <ReportStep row={current} workspace={workspace} project={project} />
            )}
          </Frame>
        )
      }}
    </Guard>
  )
}

function describe(row: Import, t: ReturnType<typeof useTranslation<'imports'>>['t']) {
  if (row.state === 'analyzed') {
    return { step: 'review' as const, title: t('review.title'), lead: t('review.lead') }
  }
  if (isRunning(row.state)) {
    return {
      step: 'import' as const,
      title: t('progress.title', { file: row.file_name }),
      lead: undefined,
    }
  }
  const title =
    row.state === 'failed'
      ? t('report.failed')
      : row.state === 'undone'
        ? t('report.undone')
        : row.state === 'cancelled'
          ? t('report.cancelled')
          : t('report.title')
  return { step: 'done' as const, title, lead: undefined }
}
