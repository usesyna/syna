import { ChevronLeft, Lock } from 'lucide-react'
import { useContext, useEffect } from 'react'
import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, Navigate, Outlet, useLocation, useNavigate } from 'react-router'
import { useMe, useProjects, useWorkspaces } from '@/api/hooks'
import type { Project, Workspace } from '@/api/hooks'
import { Page } from '@/components/Page'
import { EmptyState } from '@/components/ui/EmptyState'
import { WorkspaceUnavailable } from '@/features/account/WorkspaceUnavailable'
import { ShellPageContext } from '@/features/shell/WorkspaceContext'
import type { Crumb } from '@/features/shell/TopBar'
import { WorkspaceScope } from '@/features/shell/WorkspaceScope'
import { useWorkspaceLabel } from '@/features/shell/workspaceLabel'
import { settingsPaths } from '@/lib/paths'
import type { WorkspaceSection } from '@/lib/paths'
import { PHONE, useMediaQuery } from '@/lib/useMediaQuery'
import {
  AskButton,
  Eyebrow,
  LockedNotice,
  ProjectScopeLine,
  ScopeLine,
  SettingsFrameContext,
  useWorkspaceDeciders,
  WorkspaceEyebrow,
  WorkspaceScopeLine,
} from './frame'
import type { SettingsFrameValue } from './frame'
import {
  rememberRecentWorkspace,
  rememberSettingsPage,
  returnAddress,
  setSettingsSearchOpen,
  useSettingsSearchOpen,
} from './memory'
import { CallsView, GeneralView, LevelsView, ModelsView } from './ReadOnlyViews'
import { placeWorkspace, projectAccess, settingsPlace, workspaceAccess } from './registry'
import type { SettingsPlace } from './registry'
import { SettingsSearch } from './SettingsSearch'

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

/** Inside Settings, / opens the search and Escape returns to where Settings was opened from. */
function useSettingsKeys(back: string) {
  const navigate = useNavigate()
  const searching = useSettingsSearchOpen()
  useEffect(() => {
    function onKeyDown(event: KeyboardEvent) {
      if (event.defaultPrevented || event.metaKey || event.ctrlKey || event.altKey) return
      if (searching || typing(event.target) || layerOpen()) return
      if (event.key === '/') {
        event.preventDefault()
        setSettingsSearchOpen(true)
      } else if (event.key === 'Escape') {
        event.preventDefault()
        void navigate(back)
      }
    }
    document.addEventListener('keydown', onKeyDown)
    return () => document.removeEventListener('keydown', onKeyDown)
  }, [back, navigate, searching])
}

/** The crumbs of the top bar: Settings, the group or the workspace, the page. */
function useCrumbs(
  place: SettingsPlace | null,
  workspace: Workspace | undefined,
  project: Project | undefined,
  search: string,
): Crumb[] {
  const { t } = useTranslation('settings')
  const { t: agents } = useTranslation('agents')
  const label = useWorkspaceLabel()
  const settings: Crumb = { label: t('shell.title') }
  if (!place || place.scope === 'root') return [settings]
  if (place.scope === 'you') {
    if (place.connect) {
      const claudeCode = new URLSearchParams(search).get('client') === 'claude-code'
      return [
        settings,
        { label: t('shell.groups.you') },
        { label: t('shell.you.tokens'), href: settingsPaths.you('tokens') },
        { label: agents(claudeCode ? 'claudeCode' : 'title') },
      ]
    }
    return [settings, { label: t('shell.groups.you') }, { label: t(`shell.you.${place.section}`) }]
  }
  if (place.scope === 'server') {
    return [
      settings,
      { label: t('shell.groups.server') },
      { label: t(`shell.server.${place.section}`) },
    ]
  }
  if (place.scope === 'spaces') return [settings, { label: t('shell.spaces.title') }]
  if (place.scope === 'trash')
    return [
      settings,
      { label: t('shell.groups.workspaces'), href: settingsPaths.spaces },
      { label: t('trash.title') },
    ]
  if (!workspace) return [settings]
  const space: Crumb = { label: label(workspace), href: settingsPaths.workspace(workspace.slug) }
  if (place.scope === 'projects') return [settings, space, { label: t('shell.groups.projects') }]
  if (place.scope === 'project') {
    return [
      settings,
      space,
      { label: t('shell.groups.projects'), href: settingsPaths.projects(workspace.slug) },
      { label: project?.name ?? '' },
    ]
  }
  return [
    settings,
    space,
    { label: t(place.deleting ? 'trash.deleteWorkspace' : `shell.workspace.${place.section}`) },
  ]
}

/**
 * `/settings`: one place for every setting, grouped by who it applies to. The index replaces
 * the sidebar (see the shell); this frame gives each page where it lives, who it applies to
 * and who changes it, shows what the person may only read, and opens the search.
 */
export function SettingsShell() {
  const { t } = useTranslation('settings')
  const { pathname, search } = useLocation()
  const outer = useContext(ShellPageContext)!
  const workspaces = useWorkspaces()
  const phone = useMediaQuery(PHONE)
  const place = settingsPlace(pathname)
  const slug = placeWorkspace(place)
  const target = slug ? workspaces.find((workspace) => workspace.slug === slug) : undefined
  const workspace = target ?? outer.workspace
  const projects = useProjects(place?.scope === 'project' ? target?.id : undefined).data
  const project =
    place?.scope === 'project' ? projects?.find((item) => item.slug === place.project) : undefined
  const back = returnAddress() ?? `/w/${outer.workspace.slug}`

  const crumbs = useCrumbs(place, target, project, search)
  const setTitle = outer.setTitle
  const key = JSON.stringify(crumbs)
  useEffect(() => setTitle(JSON.parse(key) as Crumb[]), [setTitle, key])
  useEffect(() => {
    if (place && place.scope !== 'root') rememberSettingsPage(`${pathname}${search}`)
  }, [place, pathname, search])
  useEffect(() => {
    if (target) rememberRecentWorkspace(target.slug)
  }, [target])
  useSettingsKeys(back)

  const frame: SettingsFrameValue | null = place
    ? {
        place,
        eyebrow: <FrameEyebrow place={place} workspace={workspace} project={project} />,
        scope: <FrameScope place={place} workspace={workspace} project={project} />,
      }
    : null

  return (
    <WorkspaceScope workspace={workspace} keepTitle>
      <SettingsFrameContext.Provider value={frame}>
        {phone && place && place.scope !== 'root' ? (
          <div className="px-5 pt-3">
            <Link
              to={settingsPaths.root}
              className="inline-flex h-8 items-center gap-1 rounded-sm pr-2 text-sm font-semibold text-fg-muted hover:text-fg"
            >
              <ChevronLeft aria-hidden />
              {t('shell.toIndex')}
            </Link>
          </div>
        ) : null}
        <Content place={place} target={target} slug={slug} />
        <SettingsSearch current={workspace} />
      </SettingsFrameContext.Provider>
    </WorkspaceScope>
  )
}

function Content({
  place,
  target,
  slug,
}: {
  place: SettingsPlace | null
  target: Workspace | undefined
  slug: string | undefined
}) {
  const me = useMe().data!.user
  if (!place) return <NotFound />
  if (slug && !target) return <WorkspaceUnavailable slug={slug} />
  if (place.scope === 'server' && !me.is_instance_admin) return <ServerOnly />
  if (place.scope === 'workspace' && target) {
    const access = workspaceAccess(target, place.section)
    if (access === 'hidden') return <Navigate to={settingsPaths.workspace(target.slug)} replace />
    if (access === 'locked') return <WorkspaceMessage workspace={target} section={place.section} />
    if (access === 'read' && place.section !== 'pages') {
      return (
        <WorkspaceMessage workspace={target} section={place.section}>
          <ReadOnly workspace={target} section={place.section} />
        </WorkspaceMessage>
      )
    }
  }
  return <Outlet />
}

function ReadOnly({ workspace, section }: { workspace: Workspace; section: WorkspaceSection }) {
  if (section === 'general') return <GeneralView workspace={workspace} />
  if (section === 'levels') return <LevelsView workspace={workspace} />
  if (section === 'models') return <ModelsView workspace={workspace} />
  if (section === 'calls') return <CallsView workspace={workspace} />
  return null
}

/** A workspace page the person reads or may not open: what it is, who decides, whom to ask. */
function WorkspaceMessage({
  workspace,
  section,
  children,
}: {
  workspace: Workspace
  section: WorkspaceSection
  children?: ReactNode
}) {
  const { t } = useTranslation('settings')
  const label = useWorkspaceLabel()
  const frame = useContext(SettingsFrameContext)
  return (
    <Page
      eyebrow={frame?.eyebrow}
      title={t(`shell.workspace.${section}`)}
      lead={t(`shell.lead.workspace.${section}`, { name: label(workspace) })}
      below={frame?.scope}
    >
      {children}
    </Page>
  )
}

function FrameEyebrow({
  place,
  workspace,
  project,
}: {
  place: SettingsPlace
  workspace: Workspace
  project?: Project
}) {
  const { t } = useTranslation('settings')
  if (place.scope === 'trash') return null
  if (place.scope === 'you') return <Eyebrow scope="you">{t('shell.eyebrow.you')}</Eyebrow>
  if (place.scope === 'server') {
    return (
      <Eyebrow scope="server">{t('shell.eyebrow.server', { host: window.location.host })}</Eyebrow>
    )
  }
  return <WorkspaceEyebrow workspace={workspace} project={project} />
}

function FrameScope({
  place,
  workspace,
  project,
}: {
  place: SettingsPlace
  workspace: Workspace
  project?: Project
}) {
  const { t } = useTranslation('settings')
  const workspaces = useWorkspaces()
  if (place.scope === 'you') {
    return (
      <ScopeLine
        scope="you"
        who={t('shell.scope.youWho')}
        by={
          place.section === 'tokens'
            ? t('shell.scope.agentBy')
            : place.section === 'appearance'
              ? t('shell.scope.appearanceBy')
              : t('shell.scope.youBy', { count: workspaces.length })
        }
      />
    )
  }
  if (place.scope === 'server') {
    return (
      <ScopeLine scope="server" who={t('shell.scope.serverWho')} by={t('shell.scope.serverBy')} />
    )
  }
  if (place.scope === 'project') {
    return project ? <ProjectFrameScope workspace={workspace} project={project} /> : null
  }
  if (place.scope === 'workspace') {
    return <WorkspaceFrameScope workspace={workspace} section={place.section} />
  }
  return null
}

function WorkspaceFrameScope({
  workspace,
  section,
}: {
  workspace: Workspace
  section: WorkspaceSection
}) {
  const { t } = useTranslation('settings')
  const label = useWorkspaceLabel()
  const deciders = useWorkspaceDeciders(workspace)
  const access = workspaceAccess(workspace, section)
  const name = label(workspace)
  const member = access !== 'hidden' && workspace.kind !== 'personal' && workspace.role !== 'guest'
  const peopleView = section === 'people' && member && !['owner', 'admin'].includes(workspace.role)
  return (
    <>
      <WorkspaceScopeLine
        workspace={workspace}
        by={peopleView ? t('shell.scope.peopleBy', { name }) : undefined}
      />
      {peopleView ? (
        <LockedNotice
          title={t('shell.locked.people', { name })}
          action={<AskButton workspace={workspace} invite />}
        />
      ) : access === 'read' ? (
        <LockedNotice
          title={t('shell.locked.read')}
          readOnly={section === 'pages'}
          deciders={deciders}
          action={<AskButton workspace={workspace} />}
        />
      ) : access === 'locked' ? (
        <LockedNotice
          title={
            workspace.role === 'guest'
              ? t('shell.locked.guest', { name })
              : t('shell.locked.page', { name })
          }
          deciders={deciders}
          action={<AskButton workspace={workspace} />}
        />
      ) : null}
    </>
  )
}

function ProjectFrameScope({ workspace, project }: { workspace: Workspace; project: Project }) {
  const { t } = useTranslation('settings')
  if (workspace.kind === 'personal') return null
  const editable = projectAccess(project) === 'edit'
  return (
    <>
      <ProjectScopeLine workspace={workspace} project={project} editable={editable} />
      {editable ? null : (
        <LockedNotice
          title={t('shell.locked.project', { name: project.name })}
          readOnly
          action={<AskButton workspace={workspace} />}
        />
      )}
    </>
  )
}

function ServerOnly() {
  const { t } = useTranslation('settings')
  return (
    <Page title={t('shell.groups.server')}>
      <EmptyState
        icon={Lock}
        titleAs="h2"
        title={t('shell.locked.server')}
        description={t('shell.scope.serverBy')}
      />
    </Page>
  )
}

function NotFound() {
  const { t } = useTranslation('settings')
  return (
    <Page title={t('shell.title')}>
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
    </Page>
  )
}
