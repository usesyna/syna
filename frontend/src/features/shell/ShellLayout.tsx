import {
  Bot,
  FolderClosed,
  GitFork,
  HeartPulse,
  House,
  Inbox,
  KeyRound,
  LogOut,
  MessageCircle,
  Network,
  PanelLeftClose,
  PanelLeftOpen,
  PenLine,
  Search,
  ServerCog,
  Settings,
  ShieldCheck,
  Upload,
  UserRound,
  Users,
} from 'lucide-react'
import { useCallback, useEffect, useMemo, useState } from 'react'
import type { ComponentProps } from 'react'
import { useTranslation } from 'react-i18next'
import { Outlet, useLocation, useNavigate, useParams } from 'react-router'
import { errorMessage } from '@/api/errors'
import {
  hasCapability,
  isAdminRole,
  personalWorkspace,
  useInstance,
  useMe,
  useProjects,
} from '@/api/hooks'
import type { Workspace } from '@/api/hooks'
import { useSignOut } from '@/api/session'
import { Avatar } from '@/components/ui/Avatar'
import { Kbd, modKeyLabel } from '@/components/ui/Kbd'
import { useAskShortcut } from '@/features/ask/shortcut'
import { useCaptureShell } from '@/features/capture/useCaptureShell'
import { ConversationsRuntime } from '@/features/conversations/ConversationsRuntime'
import { withConversations } from '@/features/conversations/PaletteConversations'
import { ConversationsSection } from '@/features/conversations/sidebar/ConversationsSection'
import { useConversationCommands } from '@/features/conversations/useConversationCommands'
import { ActivityDock } from '@/features/files/ActivityDock'
import { useImportCommands } from '@/features/imports/useImportCommands'
import { useAutomationShell } from '@/features/automations/useAutomationShell'
import { ProjectPageTree } from '@/features/pages/tree/ProjectPageTree'
import { graphPaths } from '@/features/graph/paths'
import { healthPaths } from '@/features/health/paths'
import { canEdit } from '@/features/pages/roles'
import { usePageCommands } from '@/features/pages/usePageCommands'
import { CreateProjectDialog } from '@/features/projects/CreateProjectDialog'
import { useSyncLanguage } from '@/features/account/useSyncLanguage'
import { WorkspaceUnavailable } from '@/features/account/WorkspaceUnavailable'
import { PaletteSearch } from '@/features/search/PaletteSearch'
import { useSourceShell } from '@/features/sources/useSourceShell'
import { BoardIcon } from '@/features/whiteboards/BoardIcon'
import { useWhiteboards } from '@/features/whiteboards/api'
import { WhiteboardRows } from '@/features/whiteboards/tree/WhiteboardRows'
import { useWhiteboardCreator } from '@/features/whiteboards/useWhiteboardActions'
import { useWhiteboardCommands } from '@/features/whiteboards/useWhiteboardCommands'
import { lastWorkspace, paths, rememberWorkspace } from '@/lib/paths'
import { useToast } from '@/lib/toast'
import { PHONE, useMediaQuery } from '@/lib/useMediaQuery'
import { AppShell } from './AppShell'
import type { PaletteCommand, PaletteSearchProps } from './CommandPalette'
import { CreateWorkspaceDialog } from './CreateWorkspaceDialog'
import { NotFoundPage } from './NotFoundPage'
import { Sidebar } from './Sidebar'
import type { SidebarNavItem, SidebarProject } from './Sidebar'
import { GuestGate } from '@/features/guests/GuestGate'
import { isGuest } from '@/features/guests/access'
import { NotificationBell } from '@/features/notifications/NotificationBell'
import { TopBar } from './TopBar'
import type { Crumb } from './TopBar'
import { useShell } from './ShellContext'
import { useSidebarCollapsed, useSidebarShortcut } from './sidebarPreference'
import { ShellPageContext } from './WorkspaceContext'
import type { ShellPageValue, TopBarSlots } from './WorkspaceContext'
import { useWorkspaceLabel } from './workspaceLabel'

// ⌘K finds conversations and people too, before pages and memories.
const ShellPaletteSearch = withConversations(PaletteSearch)

// A guest finds only their conversations and people: nothing of pages, memory or search.
function NoSearch({ onResults }: PaletteSearchProps) {
  useEffect(() => onResults({ commands: [], loading: false }), [onResults])
  return null
}
const GuestPaletteSearch = withConversations(NoSearch)
const GUEST_COMMANDS = /^(conversations-|toggle-sidebar$|account$|sign-out$)/

/** The signed-in app: sidebar, top bar and the page of the current route. */
export function ShellLayout() {
  const { t } = useTranslation()
  const { t: tShell } = useTranslation('shell')
  const { t: tWhiteboards } = useTranslation('whiteboards')
  const { t: tFiles } = useTranslation('files')
  const { t: tGraph } = useTranslation('graph')
  const { workspace: slug } = useParams()
  const navigate = useNavigate()
  const { pathname } = useLocation()
  const notify = useToast()
  const me = useMe().data!
  const label = useWorkspaceLabel()
  const signOut = useSignOut()
  useSyncLanguage()
  const [creatingWorkspace, setCreatingWorkspace] = useState(false)
  const [creatingProject, setCreatingProject] = useState(false)
  const [crumbs, setCrumbs] = useState<Crumb[]>([])
  const [levelSlot, setLevelSlot] = useState<HTMLElement | null>(null)
  const [presenceSlot, setPresenceSlot] = useState<HTMLElement | null>(null)
  const [actionsSlot, setActionsSlot] = useState<HTMLElement | null>(null)

  const { workspaces } = me
  const fromUrl = slug ? workspaces.find((item) => item.slug === slug) : undefined
  const workspace: Workspace | undefined =
    fromUrl ??
    workspaces.find((item) => item.slug === lastWorkspace()) ??
    personalWorkspace(workspaces) ??
    workspaces[0]
  const unknownWorkspace = Boolean(slug) && !fromUrl

  useEffect(() => {
    if (fromUrl) rememberWorkspace(fromUrl.slug)
  }, [fromUrl])

  const workspaceName = workspace ? label(workspace) : t('app.name')
  useEffect(() => {
    document.title = crumbs
      .map((crumb) => crumb.label)
      .reverse()
      .concat(t('app.name'))
      .join(' · ')
  }, [crumbs, t])

  const setTitle = useCallback(
    (next: (string | Crumb)[]) =>
      setCrumbs(next.map((crumb) => (typeof crumb === 'string' ? { label: crumb } : crumb))),
    [],
  )
  const topBarSlots = useMemo<TopBarSlots>(
    () => ({ level: levelSlot, presence: presenceSlot, actions: actionsSlot }),
    [levelSlot, presenceSlot, actionsSlot],
  )
  const pageValue = useMemo<ShellPageValue | null>(
    () => (workspace ? { workspace, setTitle, topBarSlots } : null),
    [workspace, setTitle, topBarSlots],
  )

  const projects = useProjects(workspace?.id)
  const agentsOn = hasCapability(useInstance().data, 'mcp')
  const pageCommands = usePageCommands(workspace, pathname)
  const sourceShell = useSourceShell(workspace, pathname)
  const whiteboardCommands = useWhiteboardCommands(workspace, pathname)
  const whiteboards = useWhiteboardCreator(workspace)
  const importCommands = useImportCommands(workspace, pathname)
  useAskShortcut(workspace?.slug)
  const automationShell = useAutomationShell(workspace, pathname)
  const captureShell = useCaptureShell()
  // A personal preference: the column the sidebar takes can be given back to the page.
  const phone = useMediaQuery(PHONE)
  const [sidebarCollapsed, setSidebarCollapsed] = useSidebarCollapsed(me.user.id)
  const toggleSidebar = useCallback(
    () => setSidebarCollapsed(!sidebarCollapsed),
    [sidebarCollapsed, setSidebarCollapsed],
  )
  useSidebarShortcut(!phone, toggleSidebar)
  const conversationCommands = useConversationCommands(workspace)

  if (!workspace || !pageValue) {
    // Every account has a personal workspace; this only happens if it was removed.
    return <NotFoundPage standalone workspace />
  }

  const ws = workspace.slug
  const isPersonal = workspace.kind === 'personal'
  const guest = isGuest(workspace)

  const memberNav: (Omit<SidebarNavItem, 'current'> & { exact?: boolean })[] = [
    {
      id: 'home',
      label: t('nav.home'),
      icon: <House aria-hidden />,
      href: paths.workspace(ws),
      exact: true,
    },
    {
      id: 'ask',
      label: t('nav.ask'),
      icon: <MessageCircle aria-hidden />,
      href: paths.ask(ws),
      hint: <Kbd aria-hidden>{modKeyLabel()}J</Kbd>,
    },
    { id: 'search', label: t('nav.search'), icon: <Search aria-hidden />, href: paths.search(ws) },
    {
      id: 'memories',
      label: t('nav.memories'),
      icon: <GitFork aria-hidden />,
      href: paths.memories(ws),
    },
    {
      id: 'graph',
      label: tGraph('nav'),
      icon: <Network aria-hidden />,
      href: graphPaths.home(ws),
    },
    { id: 'review', label: t('nav.review'), icon: <Inbox aria-hidden />, href: paths.review(ws) },
    captureShell.navItem,
    ...(canEdit(workspace.role)
      ? [
          {
            id: 'health',
            label: tShell('health'),
            icon: <HeartPulse aria-hidden />,
            href: healthPaths.pages(ws),
          },
        ]
      : []),
    ...(isPersonal
      ? []
      : [
          {
            id: 'people',
            label: tShell('people'),
            icon: <Users aria-hidden />,
            href: paths.people(ws),
          },
        ]),
    ...(automationShell.navItem ? [automationShell.navItem] : []),
    ...(agentsOn
      ? [
          {
            id: 'agents',
            label: tShell('agents'),
            icon: <Bot aria-hidden />,
            href: paths.connectAgent(),
          },
        ]
      : []),
    ...(isAdminRole(workspace.role)
      ? [
          {
            id: 'settings',
            label: tShell('settings'),
            icon: <Settings aria-hidden />,
            href: paths.settings(ws),
          },
        ]
      : []),
    ...(me.user.is_instance_admin
      ? [
          {
            id: 'admin',
            label: tShell('instance'),
            icon: <ServerCog aria-hidden />,
            href: paths.admin(),
          },
        ]
      : []),
  ]
  // A guest has no areas of the workspace to go to: only their conversations.
  const navItems = guest ? [] : memberNav
  const nav: SidebarNavItem[] = navItems.map(({ exact, ...item }) => ({
    ...item,
    current: exact ? pathname === item.href : pathname.startsWith(item.href),
  }))

  const sidebarProjects: SidebarProject[] = (guest ? [] : (projects.data ?? [])).map((project) => {
    const href = paths.project(ws, project.slug)
    return {
      id: project.id,
      name: project.name,
      items: [],
      href,
      current: pathname === href,
      node: (
        <ProjectNode
          workspace={workspace}
          project={project}
          pathname={pathname}
          newItems={[
            {
              id: 'whiteboard',
              label: tWhiteboards('tree.new'),
              icon: <BoardIcon />,
              onSelect: () => whiteboards.start(project),
            },
          ]}
        >
          <WhiteboardRows workspace={workspace} project={project} pathname={pathname} />
        </ProjectNode>
      ),
    }
  })

  const doSignOut = () =>
    signOut.mutate(paths.login(), {
      onError: (error) =>
        notify({ tone: 'error', title: tShell('signOutFailed'), description: errorMessage(error) }),
    })

  const commands: PaletteCommand[] = [
    {
      id: 'ask-syna',
      label: tShell('palette.ask'),
      withSearch: (search) => tShell('palette.askAbout', { question: search }),
      group: tShell('palette.askGroup'),
      icon: <MessageCircle aria-hidden />,
      hint: <Kbd>{modKeyLabel()}J</Kbd>,
      onSelect: (search) =>
        void navigate(search ? `${paths.ask(ws)}?q=${encodeURIComponent(search)}` : paths.ask(ws)),
    },
    ...(phone
      ? []
      : [
          {
            id: 'toggle-sidebar',
            label: tShell(sidebarCollapsed ? 'palette.showSidebar' : 'palette.hideSidebar'),
            group: tShell('palette.viewGroup'),
            icon: sidebarCollapsed ? <PanelLeftOpen aria-hidden /> : <PanelLeftClose aria-hidden />,
            keywords: ['sidebar', 'navigation', 'collapse', 'barra', 'laterale', 'menu'],
            hint: <Kbd>{`${modKeyLabel()}\\`}</Kbd>,
            onSelect: toggleSidebar,
          },
        ]),
    ...conversationCommands,
    ...pageCommands,
    ...whiteboardCommands,
    ...importCommands,
    ...captureShell.commands,
    ...nav.map((item) => ({
      id: `nav-${item.id}`,
      label: item.label,
      group: t('palette.goTo'),
      icon: item.icon,
      href: item.href,
      onSelect: () => void navigate(item.href),
    })),
    ...(workspace.role === 'viewer'
      ? []
      : [
          {
            id: 'write-note',
            label: tShell('palette.writeNote'),
            group: tShell('palette.create'),
            icon: <PenLine aria-hidden />,
            onSelect: () => void navigate(`${paths.memories(ws)}?new=note`),
          },
          {
            id: 'upload-files',
            label: tFiles('palette.upload'),
            group: tShell('palette.create'),
            icon: <Upload aria-hidden />,
            keywords: ['file', 'pdf', 'carica', 'allega'],
            onSelect: () => void navigate(`${paths.memories(ws)}?new=upload`),
          },
        ]),
    ...sourceShell.commands,
    ...automationShell.commands,
    ...sidebarProjects.map((project) => ({
      id: `project-${project.id}`,
      label: project.name,
      group: tShell('palette.projects'),
      icon: <FolderClosed aria-hidden />,
      href: project.href,
      onSelect: () => void navigate(project.href!),
    })),
    ...workspaces
      .filter((item) => item.id !== workspace.id)
      .map((item) => ({
        id: `workspace-${item.id}`,
        label: tShell('palette.switchTo', { name: label(item) }),
        group: tShell('palette.workspaces'),
        icon: <Avatar name={label(item)} size="xs" shape="square" decorative />,
        onSelect: () => void navigate(paths.workspace(item.slug)),
      })),
    {
      id: 'account',
      label: tShell('palette.accountSettings'),
      group: tShell('palette.account'),
      icon: <UserRound aria-hidden />,
      onSelect: () => void navigate(paths.account),
    },
    {
      id: 'security',
      label: tShell('palette.security'),
      group: tShell('palette.account'),
      icon: <ShieldCheck aria-hidden />,
      onSelect: () => void navigate(paths.security),
    },
    {
      id: 'tokens',
      label: tShell('palette.tokens'),
      group: tShell('palette.account'),
      icon: <KeyRound aria-hidden />,
      onSelect: () => void navigate(paths.tokens),
    },
    {
      id: 'sign-out',
      label: tShell('palette.signOut'),
      group: tShell('palette.account'),
      icon: <LogOut aria-hidden />,
      onSelect: doSignOut,
    },
  ]

  const sourcesHref = paths.sources(ws)

  return (
    <ShellPageContext.Provider value={pageValue}>
      <AppShell
        commands={guest ? commands.filter((item) => GUEST_COMMANDS.test(item.id)) : commands}
        paletteSearch={guest ? GuestPaletteSearch : ShellPaletteSearch}
        sidebarCollapsed={sidebarCollapsed}
        onSidebarCollapsedChange={setSidebarCollapsed}
        sidebar={
          <Sidebar
            workspace={{ id: workspace.id, name: workspaceName }}
            workspaces={workspaces.map((item) => ({ id: item.id, name: label(item) }))}
            onWorkspaceSelect={(id) => {
              const target = workspaces.find((item) => item.id === id)
              if (target) void navigate(paths.workspace(target.slug))
            }}
            onCreateWorkspace={() => setCreatingWorkspace(true)}
            nav={nav}
            conversations={isPersonal ? undefined : <ConversationsSection workspace={workspace} />}
            projects={sidebarProjects}
            onCreateProject={
              isAdminRole(workspace.role) ? () => setCreatingProject(true) : undefined
            }
            projectsLoading={projects.isPending}
            sources={sourceShell.sources}
            onAddSource={sourceShell.onAdd}
            sourcesHref={sourcesHref}
            sourcesCurrent={pathname.startsWith(sourcesHref)}
            conversationsOnly={guest}
            user={{
              name: me.user.name,
              role: isPersonal ? me.user.email : t(`roles.${workspace.role}`),
            }}
            onOpenAccount={() => void navigate(paths.account)}
            onOpenSettings={
              isAdminRole(workspace.role) ? () => void navigate(paths.settings(ws)) : undefined
            }
            onSignOut={doSignOut}
          />
        }
        topBar={
          <TopBar
            breadcrumb={crumbs.length ? crumbs : [{ label: workspaceName }]}
            levelControl={<span ref={setLevelSlot} className="contents" />}
            presence={<span ref={setPresenceSlot} className="contents" />}
            actions={<span ref={setActionsSlot} className="contents" />}
            bell={<NotificationBell workspace={workspace} />}
          />
        }
      >
        <CloseDrawerOnNavigate pathname={pathname} />
        {/* Inside the shell, so it can keep the end of the page clear; it renders in a portal. */}
        <ActivityDock />
        {unknownWorkspace ? (
          <WorkspaceUnavailable slug={slug!} />
        ) : guest ? (
          <GuestGate slug={ws}>
            <Outlet />
          </GuestGate>
        ) : (
          <Outlet />
        )}
      </AppShell>
      <CreateWorkspaceDialog open={creatingWorkspace} onOpenChange={setCreatingWorkspace} />
      <CreateProjectDialog
        workspace={workspace}
        workspaceLabel={workspaceName}
        open={creatingProject}
        onOpenChange={setCreatingProject}
      />
      {captureShell.dialog}
      {isPersonal ? null : <ConversationsRuntime workspace={workspace} />}
    </ShellPageContext.Provider>
  )
}

/** A project in the sidebar: its pages, then its whiteboards. */
function ProjectNode(props: Omit<ComponentProps<typeof ProjectPageTree>, 'hasOtherRows'>) {
  const boards = useWhiteboards(props.project.id)
  return (
    <ProjectPageTree
      {...props}
      hasOtherRows={Boolean(boards.data?.some((board) => !board.parent_page_id))}
    />
  )
}

/**
 * On a phone the sidebar is a sheet: following one of its links closes it. A
 * new page also starts at its top, since every page scrolls in the same sheet.
 */
function CloseDrawerOnNavigate({ pathname }: { pathname: string }) {
  const { setSidebarOpen, scrollElement } = useShell()
  useEffect(() => setSidebarOpen(false), [pathname, setSidebarOpen])
  useEffect(() => {
    scrollElement?.scrollTo({ top: 0 })
  }, [pathname, scrollElement])
  return null
}
