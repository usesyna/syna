import { FilePlus, Files, FileUp } from 'lucide-react'
import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import type { Project, Workspace } from '@/api/hooks'
import { EmptyState } from '@/components/ui/EmptyState'
import { useRecordProgress } from '@/features/home/progress'
import { importPaths } from '@/features/imports/paths'
import { PageScreen } from '@/features/pages/page/PageRoute'
import { canEditIn } from '@/features/pages/roles'
import { useOpenTemplateGallery } from '@/features/pages/templates/galleryContext'
import { usePageActions } from '@/features/pages/usePageActions'
import { useCurrentWorkspace, usePageTitle } from '@/features/shell/WorkspaceContext'
import { useProjectHome } from './home'
import { ProjectActivity } from './ProjectActivity'
import { ProjectContents } from './ProjectContents'
import { RecentPages } from './RecentPages'
import { useProjectScope } from './scope'

/** What a project opens on: the page its admins chose, for who can read it, or the overview. */
export function ProjectHomePage() {
  const project = useProjectScope()!
  const home = useProjectHome(project.id)
  if (home.isPending) return null
  return home.data ? (
    <PageScreen
      projectSlug={project.slug}
      pageId={home.data}
      homeOf={project.name}
      fallback={<ProjectOverviewPage />}
    />
  ) : (
    <ProjectOverviewPage />
  )
}

/** The Overview tab of a project: what changed lately, then everything it holds. */
export function ProjectOverviewPage() {
  const { t } = useTranslation('projects')
  const workspace = useCurrentWorkspace()
  const project = useProjectScope()!
  usePageTitle(project.name)
  useRecordProgress(workspace.id, 'browsed')

  return (
    <div className="px-4 pt-6 pb-16 sm:px-8">
      <div className="max-w-200">
        <h2 className="sr-only">{t('tabs.overview')}</h2>
        {project.is_default ? (
          <p className="mb-6 max-w-(--measure) text-fg-muted">{t('home.default')}</p>
        ) : null}
        <ProjectContents
          workspace={workspace}
          project={project}
          empty={<FirstSteps workspace={workspace} project={project} />}
          before={
            <section aria-label={t('home.latest')} className="mb-10">
              <ProjectActivity
                key={project.id}
                projectId={project.id}
                projectSlug={project.slug}
                workspaceSlug={workspace.slug}
              />
              <RecentPages workspace={workspace} project={project} />
            </section>
          }
        />
      </div>
    </div>
  )
}

/** A project with nothing in it: the three ways to begin, for who can write. */
function FirstSteps({ workspace, project }: { workspace: Workspace; project: Project }) {
  const { t } = useTranslation('projects')
  const actions = usePageActions(workspace, project)
  const openGallery = useOpenTemplateGallery()
  if (!canEditIn(project)) {
    return (
      <EmptyState titleAs="h3" title={t('home.emptyTitle')} description={t('home.emptyBody')} />
    )
  }
  return (
    <section aria-labelledby="project-start">
      <h3
        id="project-start"
        className="font-display text-xl leading-snug font-semibold tracking-heading"
      >
        {t('start.title')}
      </h3>
      <ul className="mt-4 grid gap-3 sm:grid-cols-3">
        <li>
          <button
            type="button"
            className={choice}
            disabled={actions.creating}
            onClick={() => actions.createPage(null)}
          >
            <Choice icon={<FilePlus aria-hidden />} name="blank" />
          </button>
        </li>
        <li>
          <button type="button" className={choice} onClick={() => openGallery('page', project)}>
            <Choice icon={<Files aria-hidden />} name="template" />
          </button>
        </li>
        <li>
          <Link to={importPaths.start(workspace.slug, project.slug)} className={choice}>
            <Choice icon={<FileUp aria-hidden />} name="import" />
          </Link>
        </li>
      </ul>
    </section>
  )
}

const choice =
  'press grid h-full w-full content-start gap-1.5 rounded-lg border border-border p-4 text-left shadow-control transition-[border-color,box-shadow] duration-(--duration-fast) ease-out hover:border-border-strong hover:shadow-pop focus-visible:shadow-focus focus-visible:outline-none'

function Choice({ icon, name }: { icon: ReactNode; name: 'blank' | 'template' | 'import' }) {
  const { t } = useTranslation('projects')
  return (
    <>
      <span className="mb-1 text-fg-muted [&_svg]:size-5">{icon}</span>
      <span className="font-semibold">{t(`start.${name}`)}</span>
      <span className="text-sm text-fg-muted">{t(`start.${name}Help`)}</span>
    </>
  )
}
