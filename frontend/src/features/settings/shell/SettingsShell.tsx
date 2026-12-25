import { ChevronLeft, Lock } from 'lucide-react'
import { Suspense, useContext, useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, Navigate, useLocation, useNavigate } from 'react-router'
import { useMe, useProjects, useWorkspaces } from '@/api/hooks'
import type { Project, Workspace } from '@/api/hooks'
import { ListLoading } from '@/components/ListLoading'
import { LoadError } from '@/components/LoadError'
import { EmptyState } from '@/components/ui/EmptyState'
import { WorkspaceUnavailable } from '@/features/account/WorkspaceUnavailable'
import { ProjectScopeContext } from '@/features/projects/scope'
import type { Crumb } from '@/features/shell/TopBar'
import { ShellPageContext } from '@/features/shell/WorkspaceContext'
import { WorkspaceScope } from '@/features/shell/WorkspaceScope'
import { useShell } from '@/features/shell/ShellContext'
import { useWorkspaceLabel } from '@/features/shell/workspaceLabel'
import { settingsPaths } from '@/lib/paths'
import { PHONE, useMediaQuery } from '@/lib/useMediaQuery'
import { joinNames, useManagers, usePageName } from '../lines/names'
import { pageClosed, workspacePages } from '../lines/registry'
import type { PageId, WorkspacePage } from '../lines/registry'
import { SettingsSheet, SheetHead } from '../lines/SettingsPage'
import { PAGES } from '../pages'
import { TenancyTrashPage } from '../trash/TrashPages'
import { AskButton } from './frame'
import {
  focusSettingsSearch,
  lastSettingsPage,
  rememberRecentProject,
  rememberRecentWorkspace,
  rememberSettingsPage,
  returnAddress,
  setSettingsQuery,
  useSettingsSearchFocus,
} from './memory'
import { movedPage, placeWorkspace, settingsPlace, withQuery } from './registry'
import type { SettingsPlace } from './registry'
import { useSettingsSearch } from './search'
import { SearchResults } from './SettingsSearch'
import { SettingsHome, SettingsSearchField } from './SettingsIndex'

/** Whether a key press comes from a field the person types in. */
function typing(target: EventTarget | null): boolean {
  const element = target as HTMLElement | null
  return Boolean(
    element &&
    (element.isContentEditable || /^(INPUT|TEXTAREA|SELECT)$/.test(element.tagName ?? '')),
  )
}

/** Something floating is open (a dialog, a menu, a popover): Escape belongs to it. */
function layerOpen(): boolean {
  return Boolean(
    document.querySelector(
      '[role=dialog], [role=alertdialog], [role=menu], [data-radix-popper-content-wrapper]',
    ),
  )
}

/** Inside Settings, / goes to the search and Escape returns to where Settings was opened from. */
function useSettingsKeys(back: string) {
  const navigate = useNavigate()
  useEffect(() => {
    function onKeyDown(event: KeyboardEvent) {
      if (event.defaultPrevented || event.metaKey || event.ctrlKey || event.altKey) return
      if (typing(event.target) || layerOpen()) return
      if (event.key === '/') {
        event.preventDefault()
        focusSettingsSearch()
      } else if (event.key === 'Escape') {
        event.preventDefault()
        void navigate(back)
      }
    }
    document.addEventListener('keydown', onKeyDown)
    return () => document.removeEventListener('keydown', onKeyDown)
  }, [back, navigate])
}

/** The crumbs of the top bar: Settings, the group or the workspace, the page. */
function useCrumbs(
  place: SettingsPlace | null,
  workspace: Workspace | undefined,
  project: Project | undefined,
): Crumb[] {
  const { t } = useTranslation('settings')
  const label = useWorkspaceLabel()
  const name = usePageName()
  const settings: Crumb = { label: t('shell.title') }
  if (place?.scope === 'trash') return [settings, { label: t('menu.deleted') }]
  if (place?.scope !== 'page') return [settings]
  if (place.page.startsWith('you.'))
    return [settings, { label: t('shell.groups.you') }, { label: name(place.page) }]
  if (place.page.startsWith('server.'))
    return [settings, { label: t('menu.administration') }, { label: name(place.page) }]
  if (!workspace) return [settings]
  const space: Crumb = { label: label(workspace), href: settingsPaths.workspace(workspace.slug) }
  if (place.project) return [settings, space, { label: project?.name ?? '' }]
  return [settings, space, { label: name(place.page) }]
}

/**
 * `/settings`: one place for every setting. The index replaces the sidebar (see the shell);
 * this reads the address, draws its page, and puts the results of the search in its place.
 */
export function SettingsShell() {
  const { t } = useTranslation('settings')
  const { pathname, search: query } = useLocation()
  const outer = useContext(ShellPageContext)!
  const workspaces = useWorkspaces()
  const phone = useMediaQuery(PHONE)
  const moved = movedPage(pathname)
  const place = settingsPlace(pathname)
  const slug = placeWorkspace(place)
  const target = slug ? workspaces.find((workspace) => workspace.slug === slug) : undefined
  const index = place?.scope === 'root' || place?.scope === 'spaces'
  // On a phone the index says in the address which workspace it shows.
  const shown = index ? new URLSearchParams(query).get('w') : null
  const workspace = target ?? workspaces.find((item) => item.slug === shown) ?? outer.workspace
  const projectSlug = place?.scope === 'page' ? place.project : undefined
  const projects = useProjects(
    projectSlug && target && target.role !== 'guest' ? target.id : undefined,
  )
  const found = projects.data?.find((item) => item.slug === projectSlug)
  // A change of who opens it reads the list again from nothing: the page stays meanwhile.
  const [last, setLast] = useState<{ project: Project; workspaceId: string } | null>(null)
  if (found && target && found !== last?.project)
    setLast({ project: found, workspaceId: target.id })
  const project =
    found ??
    (projects.isPending && last?.workspaceId === target?.id && last?.project.slug === projectSlug
      ? last?.project
      : undefined)
  const back = returnAddress() ?? `/w/${outer.workspace.slug}`
  const search = useSettingsSearch(workspace, project)

  const crumbs = useCrumbs(place, target, project)
  const setTitle = outer.setTitle
  const key = JSON.stringify(crumbs)
  useEffect(() => setTitle(JSON.parse(key) as Crumb[]), [setTitle, key])
  useEffect(() => {
    if (place?.scope === 'page') rememberSettingsPage(pathname)
  }, [place?.scope, pathname])
  // Leaving the page for another, also through a result, ends the search.
  useEffect(() => () => setSettingsQuery(''), [pathname])
  useEffect(() => {
    if (target) rememberRecentWorkspace(target.slug)
  }, [target])
  useEffect(() => {
    if (target && project) rememberRecentProject(target.slug, project.slug)
  }, [target, project])
  useSettingsKeys(back)

  if (moved) return <Navigate to={withQuery(moved, query)} replace />
  if (slug && !target) return <WorkspaceUnavailable slug={slug} />

  const results = search.query ? (
    <SearchResults
      search={search}
      workspace={workspace}
      field={phone ? index ? null : <SettingsSearchField className="mb-5" /> : <LooseField />}
    />
  ) : null
  return (
    <WorkspaceScope workspace={workspace} keepTitle>
      <ProjectScopeContext.Provider value={project ?? null}>
        {phone && !index ? (
          <div className="px-5 pt-3">
            <Link
              to={settingsPaths.root}
              className="inline-flex h-8 items-center gap-1 rounded-sm pr-2 text-sm font-medium text-fg-muted hover:text-fg"
            >
              <ChevronLeft aria-hidden />
              {t('menu.back')}
            </Link>
          </div>
        ) : null}
        {index && phone ? (
          <SettingsHome appWorkspace={outer.workspace} workspace={workspace} results={results} />
        ) : results ? (
          results
        ) : index ? (
          <Navigate to={lastSettingsPage() ?? settingsPaths.you('profile')} replace />
        ) : place?.scope === 'trash' ? (
          <TenancyTrashPage />
        ) : place?.scope === 'page' && !place.project ? (
          <PlacePage page={place.page} workspace={workspace} />
        ) : place?.scope === 'page' && projects.isError ? (
          <LoadError error={projects.error} onRetry={() => void projects.refetch()} />
        ) : place?.scope === 'page' && projects.isPending && projects.isEnabled && !project ? (
          <ListLoading rows={6} />
        ) : place?.scope === 'page' && project ? (
          <PlacePage key={project.id} page={place.page} workspace={workspace} />
        ) : (
          <NotFound />
        )}
      </ProjectScopeContext.Provider>
    </WorkspaceScope>
  )
}

/** The search field over the results while the index is collapsed. */
function LooseField() {
  const asked = useSettingsSearchFocus()
  const { sidebarCollapsed } = useShell()
  return sidebarCollapsed ? <SettingsSearchField key={asked} className="mb-5" /> : null
}

function PlacePage({ page, workspace }: { page: PageId; workspace: Workspace }) {
  const me = useMe().data!.user
  if (page.startsWith('server.') && !me.is_instance_admin) return <ServerOnly />
  if (page.startsWith('ws.')) {
    const section = page.slice(3) as WorkspacePage
    if (!workspacePages(workspace).includes(section))
      return <Navigate to={settingsPaths.workspace(workspace.slug)} replace />
    if (pageClosed(workspace, section)) return <ClosedPage page={page} workspace={workspace} />
  }
  const Component = PAGES[page]
  return (
    <Suspense fallback={<ListLoading rows={6} />}>
      {/* A page starts again for another workspace: no field keeps what was typed for the first. */}
      <Component key={page.startsWith('you.') ? page : `${page}-${workspace.id}`} />
    </Suspense>
  )
}

/** A page this person may not open: who can, and whom to ask. */
function ClosedPage({ page, workspace }: { page: PageId; workspace: Workspace }) {
  const { t, i18n } = useTranslation('settings')
  const name = usePageName()
  const label = useWorkspaceLabel()(workspace)
  const managers = useManagers(workspace)
  return (
    <SettingsSheet>
      <SheetHead
        title={name(page)}
        sentence={
          managers.length && managers.length <= 3
            ? t('page.closedNamed', {
                count: managers.length,
                names: joinNames(managers, i18n.language),
                workspace: label,
              })
            : t('page.closed', { workspace: label })
        }
      />
      <AskButton workspace={workspace} />
    </SettingsSheet>
  )
}

function ServerOnly() {
  const { t } = useTranslation('settings')
  return (
    <SettingsSheet>
      <EmptyState
        icon={Lock}
        titleAs="h2"
        title={t('shell.locked.server')}
        description={t('page.forServer')}
      />
    </SettingsSheet>
  )
}

function NotFound() {
  const { t } = useTranslation('settings')
  return (
    <SettingsSheet>
      <EmptyState
        icon={Lock}
        titleAs="h2"
        title={t('shell.locked.notFound')}
        description={
          <Link
            to={settingsPaths.you('profile')}
            className="font-semibold text-secondary-text hover:underline"
          >
            {t('shell.locked.toProfile')}
          </Link>
        }
      />
    </SettingsSheet>
  )
}
