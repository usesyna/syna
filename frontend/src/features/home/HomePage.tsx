import { useQueries } from '@tanstack/react-query'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { isAdminRole, useDefaultProject, useLevels, useMe, useProjects } from '@/api/hooks'
import type { Workspace } from '@/api/hooks'
import { LevelTag } from '@/components/LevelTag'
import { Page } from '@/components/Page'
import { Skeleton } from '@/components/ui/Skeleton'
import { fetchChildren, isPageNode, pageKeys } from '@/features/pages/api'
import { PageIcon } from '@/features/pages/PageIcon'
import { pagePaths } from '@/features/pages/paths'
import { useHasPages } from '@/features/pages/ProjectPages'
import { timeAgo } from '@/features/pages/time'
import { useCurrentWorkspace, usePageTitle } from '@/features/shell/WorkspaceContext'
import { useConnections } from '@/features/sources/api'
import { useWorkspaceLabel } from '@/features/shell/workspaceLabel'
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
  const checklist = isAdmin && !workspace.is_sample
  // Assumed on screen until the checklist says otherwise, so the list never flashes in first.
  const [checklistShown, setChecklistShown] = useState(true)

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
        {checklist ? (
          <SetupChecklist workspace={workspace} quiet={fresh} onShownChange={setChecklistShown} />
        ) : null}
        {/* One thing to do at a time: what changed waits until the setup is done or hidden. */}
        {!unknown && !fresh && !(checklist && checklistShown) ? (
          <RecentlyUpdated workspace={workspace} />
        ) : null}
      </div>
    </Page>
  )
}

/** How many pages the home lists. */
const RECENT = 8

/** The pages at the top of every project, most recently updated first: what moved lately. */
function RecentlyUpdated({ workspace }: { workspace: Workspace }) {
  const { t, i18n } = useTranslation('home')
  const projects = useProjects(workspace.id)
  const levels = useLevels(workspace.id)
  const roots = useQueries({
    queries: (projects.data ?? []).map((project) => ({
      queryKey: pageKeys.children(project.id, null),
      queryFn: () => fetchChildren(project.id, null),
      staleTime: 30_000,
    })),
  })
  const pages = (projects.data ?? [])
    .flatMap((project, index) =>
      (roots[index]?.data ?? []).filter(isPageNode).map((page) => ({ page, project })),
    )
    .sort((a, b) => b.page.updated_at.localeCompare(a.page.updated_at))
    .slice(0, RECENT)
  if (pages.length === 0) return null
  const showLevels = workspace.kind !== 'personal'

  return (
    <section aria-labelledby="recent-title" className="min-w-0">
      <h2 id="recent-title" className="font-display text-xl font-semibold tracking-heading">
        {t('recent.title')}
      </h2>
      <ul className="mt-3 border-y border-border">
        {pages.map(({ page, project }) => {
          const level = levels.data?.find((item) => item.rank === page.level_rank)
          return (
            <li key={page.id} className="border-t border-border first:border-t-0">
              <Link
                to={pagePaths.page(workspace.slug, project.slug, page.id)}
                className="flex items-center gap-3 rounded-sm px-2 py-2.5 transition-colors duration-(--duration-fast) ease-out hover:bg-subtle focus-visible:shadow-focus focus-visible:outline-none"
              >
                <PageIcon kind={page.kind} icon={page.icon} className="text-fg-subtle" />
                <span className="flex min-w-0 flex-1 flex-col sm:flex-row sm:items-center sm:gap-3">
                  <span
                    className={
                      page.title ? 'min-w-0 flex-1 truncate font-medium' : 'flex-1 text-fg-subtle'
                    }
                  >
                    {page.title || t('recent.untitled')}
                  </span>
                  <span className="truncate text-xs text-fg-subtle sm:max-w-[40%] sm:text-sm">
                    {project.name}
                  </span>
                </span>
                {showLevels && level ? <LevelTag level={level} /> : null}
                <span className="hidden text-xs whitespace-nowrap text-fg-subtle sm:inline">
                  {timeAgo(page.updated_at, i18n.language)}
                </span>
              </Link>
            </li>
          )
        })}
      </ul>
    </section>
  )
}
