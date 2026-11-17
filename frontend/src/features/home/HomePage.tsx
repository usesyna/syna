import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { isAdminRole, useDefaultProject, useMe } from '@/api/hooks'
import type { Project, Workspace } from '@/api/hooks'
import { Page } from '@/components/Page'
import { Skeleton } from '@/components/ui/Skeleton'
import { useHasPages } from '@/features/pages/ProjectPages'
import { useCurrentWorkspace, usePageTitle } from '@/features/shell/WorkspaceContext'
import { useConnections } from '@/features/sources/api'
import { useWorkspaceLabel } from '@/features/shell/workspaceLabel'
import { paths } from '@/lib/paths'
import { FirstRun } from './FirstRun'
import { SampleBanner } from './SampleBanner'
import { SetupChecklist } from './SetupChecklist'

export function HomePage() {
  const { t } = useTranslation('home')
  const workspace = useCurrentWorkspace()
  const label = useWorkspaceLabel()(workspace)
  const me = useMe().data
  const isPersonal = workspace.kind === 'personal'
  const isAdmin = isAdminRole(workspace.role)
  const canWrite = isAdmin || workspace.role === 'editor'
  const project = useDefaultProject(workspace.id)
  const hasPages = useHasPages(workspace.id)
  const connections = useConnections(workspace.id)
  usePageTitle(t('title'))

  const firstName = me?.user.name.split(/\s+/)[0] ?? ''
  // Brand new: nothing to read yet, so the home says what Syna is and how to begin.
  const unknown = hasPages === undefined || connections.isPending
  const fresh = !unknown && hasPages === false && (connections.data?.length ?? 0) === 0
  const lead = fresh
    ? `${isPersonal ? t('firstRun.introPersonal') : t('firstRun.introCompany')} ${t('firstRun.ask')}`
    : isPersonal
      ? t('leadPersonal')
      : isAdmin
        ? t('leadCompany', { workspace: label })
        : t('leadMember', { workspace: label })

  return (
    <Page title={t('welcome', { name: firstName })} lead={lead}>
      <div className="grid gap-8">
        {workspace.is_sample ? <SampleBanner workspace={workspace} /> : null}
        {unknown ? (
          <div aria-busy className="grid gap-3">
            <Skeleton className="h-28 w-full rounded-lg" />
          </div>
        ) : fresh ? (
          <FirstRun workspace={workspace} project={project} canWrite={canWrite} />
        ) : null}
        {isAdmin && !workspace.is_sample ? <SetupChecklist workspace={workspace} /> : null}
        {!unknown && !fresh ? <JumpIn workspace={workspace} project={project} /> : null}
      </div>
    </Page>
  )
}

/** Where to go once there is something to read: ask, search, or open the project. */
function JumpIn({ workspace, project }: { workspace: Workspace; project: Project | undefined }) {
  const { t } = useTranslation('home')
  const items = [
    {
      id: 'ask',
      href: paths.ask(workspace.slug),
      title: t('jump.ask.title'),
      body: t('jump.ask.body'),
    },
    {
      id: 'search',
      href: paths.search(workspace.slug),
      title: t('jump.search.title'),
      body: t('jump.search.body'),
    },
    ...(project
      ? [
          {
            id: 'project',
            href: paths.project(workspace.slug, project.slug),
            title: t('jump.project.title', { project: project.name }),
            body: t('jump.project.body'),
          },
        ]
      : []),
  ]
  return (
    <section aria-labelledby="jump-title">
      <h2 id="jump-title" className="font-display text-xl font-semibold tracking-heading">
        {t('jump.title')}
      </h2>
      <ul className="mt-4 grid gap-3 sm:grid-cols-3">
        {items.map((item) => (
          <li key={item.id}>
            <Link
              to={item.href}
              className="press flex h-full flex-col gap-1 rounded-lg border border-border p-4 transition-colors duration-(--duration-fast) ease-out hover:bg-subtle focus-visible:shadow-focus focus-visible:outline-none"
            >
              <span className="font-semibold">{item.title}</span>
              <span className="text-sm text-fg-muted">{item.body}</span>
            </Link>
          </li>
        ))}
      </ul>
    </section>
  )
}
