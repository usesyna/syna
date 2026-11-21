import {
  FolderClosed,
  KeyRound,
  LogOut,
  MessageCircle,
  PanelLeftClose,
  PanelLeftOpen,
  PenLine,
  ShieldCheck,
  Upload,
  UserRound,
} from 'lucide-react'
import { useCallback, useEffect, useMemo, useState } from 'react'
import type { ComponentProps } from 'react'
import { useTranslation } from 'react-i18next'
import { Outlet, useLocation, useNavigate, useParams } from 'react-router'
import { errorMessage } from '@/api/errors'
import { isAdminRole, useInstance, useMe, useProjects } from '@/api/hooks'
import type { Workspace } from '@/api/hooks'
import { useSignOut } from '@/api/session'
import { Avatar } from '@/components/ui/Avatar'
import { Kbd, modKeyLabel } from '@/components/ui/Kbd'
import { useAskShortcut } from '@/features/ask/shortcut'
import { useCaptureShell } from '@/features/capture/useCaptureShell'
import { ConversationsRuntime } from '@/features/conversations/ConversationsRuntime'
import { PhotoDirectory } from '@/features/account/avatar/PhotoDirectory'
import { withConversations } from '@/features/conversations/PaletteConversations'
import { useConversations } from '@/features/conversations/api'
import { ConversationsSection } from '@/features/conversations/sidebar/ConversationsSection'
import { showsConversations } from '@/features/conversations/sidebar/groups'
import { useConversationCommands } from '@/features/conversations/useConversationCommands'
import { ActivityDock } from '@/features/files/ActivityDock'
import { useImportCommands } from '@/features/imports/useImportCommands'
import { useAutomationShell } from '@/features/automations/useAutomationShell'
import { ProjectPageTree } from '@/features/pages/tree/ProjectPageTree'
import { usePageCommands } from '@/features/pages/usePageCommands'
import { CreateProjectDialog } from '@/features/projects/CreateProjectDialog'
import { UserMenuSheet } from '@/features/account/status/UserMenu'
import { useSyncTextSize } from '@/features/account/textSize'
import { useSyncLanguage } from '@/features/account/useSyncLanguage'
import { WorkspaceUnavailable } from '@/features/account/WorkspaceUnavailable'
import { PaletteSearch } from '@/features/search/PaletteSearch'
import { SidebarArrangementProvider } from '@/features/sidebar/context'
import { SECTION_KEYS } from '@/features/sidebar/layout'
import type { SectionKey } from '@/features/sidebar/layout'
import {
  FavouritesProvider,
  FavouriteStar,
  useFavouriteCommand,
} from '@/features/sidebar/FavouriteControls'
import { favouriteOnScreen } from '@/features/sidebar/favourites'
import { useFavouriteActions, useFavouritesFreshness } from '@/features/sidebar/favouritesApi'
import { FavouritesSection } from '@/features/sidebar/FavouritesSection'
import { MoreGroup } from '@/features/sidebar/MoreGroup'
import { isAllProjectsCurrent, placePaths } from '@/features/sidebar/places'
import { isCurrentTool, usePlaceEntries, useToolEntries } from '@/features/sidebar/registry'
import { SourceAttention } from '@/features/sources/SourceAttention'
import { useSourceShell } from '@/features/sources/useSourceShell'
import { BoardIcon } from '@/features/whiteboards/BoardIcon'
import { useWhiteboards } from '@/features/whiteboards/api'
import { WhiteboardRows } from '@/features/whiteboards/tree/WhiteboardRows'
import { useWhiteboardCreator } from '@/features/whiteboards/useWhiteboardActions'
import { useWhiteboardCommands } from '@/features/whiteboards/useWhiteboardCommands'
import { paths, rememberWorkspace } from '@/lib/paths'
import { rememberRecentWorkspace } from '@/features/settings/shell/memory'
import { SettingsSidebar } from '@/features/settings/shell/SettingsIndex'
import { useSettingsShortcut } from '@/features/settings/shell/shortcut'
import { useToast } from '@/lib/toast'
import { PHONE, useMediaQuery } from '@/lib/useMediaQuery'
import { AppShell } from './AppShell'
import type { PaletteCommand, PaletteSearchProps } from './CommandPalette'
import { CreateWorkspaceDialog } from './CreateWorkspaceDialog'
import { landingWorkspace } from './landing'
import { NotFoundPage } from './NotFoundPage'
import { Sidebar } from './Sidebar'
import type { SidebarNavItem, SidebarProject } from './Sidebar'
import { GuestGate } from '@/features/guests/GuestGate'
import { isGuest } from '@/features/guests/access'
import { NotificationBell } from '@/features/notifications/NotificationBell'
import { workspaceTabs } from '@/features/projects/tabs'
import { useReviewCount } from '@/features/review/api'
import { TopBar } from './TopBar'
import type { Crumb } from './TopBar'
import { useShell } from './ShellContext'
import { useSidebarCollapsed, useSidebarShortcut } from './sidebarPreference'
import { ShellPageContext } from './WorkspaceContext'
import type { ShellPageValue, TopBarSlots } from './WorkspaceContext'
import { useWorkspaceLabel } from './workspaceLabel'

// Sources live in their projects: a layout saved before may still name the section, and it is
// left out with everything else that no longer exists.
const SECTIONS: SectionKey[] = SECTION_KEYS.filter((key) => key !== 'sources')
const PERSONAL_SECTIONS: SectionKey[] = SECTIONS.filter((key) => key !== 'conversations')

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
  const { workspace: slug } = useParams()
  const navigate = useNavigate()
  const { pathname } = useLocation()
  const notify = useToast()
  const me = useMe().data!
  const label = useWorkspaceLabel()
  const signOut = useSignOut()
  useSyncLanguage()
  useSyncTextSize()
  const [creatingWorkspace, setCreatingWorkspace] = useState(false)
  const [creatingProject, setCreatingProject] = useState(false)
  const [crumbs, setCrumbs] = useState<Crumb[]>([])
  const [backSlot, setBackSlot] = useState<HTMLElement | null>(null)
  const [levelSlot, setLevelSlot] = useState<HTMLElement | null>(null)
  const [presenceSlot, setPresenceSlot] = useState<HTMLElement | null>(null)
  const [actionsSlot, setActionsSlot] = useState<HTMLElement | null>(null)

  const { workspaces } = me
  const fromUrl = slug ? workspaces.find((item) => item.slug === slug) : undefined
  const workspace: Workspace | undefined = fromUrl ?? landingWorkspace(workspaces)
  const unknownWorkspace = Boolean(slug) && !fromUrl

  useEffect(() => {
    if (!fromUrl) return
    rememberWorkspace(fromUrl.slug)
    rememberRecentWorkspace(fromUrl.slug)
  }, [fromUrl])
  const inSettings = pathname === '/settings' || pathname.startsWith('/settings/')
  const openSettings = useSettingsShortcut()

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
    () => ({ back: backSlot, level: levelSlot, presence: presenceSlot, actions: actionsSlot }),
    [backSlot, levelSlot, presenceSlot, actionsSlot],
  )
  const pageValue = useMemo<ShellPageValue | null>(
    () => (workspace ? { workspace, setTitle, topBarSlots } : null),
    [workspace, setTitle, topBarSlots],
  )

  const projects = useProjects(workspace?.id)
  // What waits for review across the workspace, on the "All projects" row, for those who review.
  const reviews =
    Boolean(workspace) && workspaceTabs(workspace!, projects.data ?? []).includes('review')
  const reviewCount = useReviewCount(workspace?.id ?? '', undefined, reviews).data
  const instance = useInstance()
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
  // A personal workspace lists only the conversations of other workspaces shown everywhere.
  const listedInPersonal = useConversations(
    workspace?.kind === 'personal' ? workspace.id : undefined,
  ).data
  const toolEntries = useToolEntries(workspace, { capture: captureShell.navItem })
  const placeEntries = usePlaceEntries(workspace, { automations: automationShell.navItem })
  const withFavourites = workspace && !isGuest(workspace) ? workspace : undefined
  const favouriteActions = useFavouriteActions(withFavourites?.id)
  const favourites = withFavourites ? favouriteActions : null
  useFavouritesFreshness(withFavourites?.id)
  const onScreen = withFavourites
    ? favouriteOnScreen(pathname, withFavourites.slug, projects.data)
    : null
  // A project's tabs name the tab last: the project is named by itself.
  const onScreenName =
    (onScreen?.kind === 'project'
      ? projects.data?.find((project) => project.id === onScreen.target_id)?.name
      : crumbs.at(-1)?.label) ?? ''
  const favouriteCommand = useFavouriteCommand(favourites, onScreen, onScreenName)

  if (!workspace || !pageValue) {
    // Every account has a personal workspace; this only happens if it was removed.
    return <NotFoundPage standalone workspace />
  }

  const ws = workspace.slug
  const isPersonal = workspace.kind === 'personal'
  const guest = isGuest(workspace)
  const withConversations = showsConversations(workspace, listedInPersonal)

  const nav: SidebarNavItem[] = toolEntries.map((entry) => ({
    ...entry,
    current: isCurrentTool(entry, pathname),
  }))

  const sidebarProjects: SidebarProject[] = (guest ? [] : (projects.data ?? [])).map((project) => {
    const href = paths.project(ws, project.slug)
    return {
      id: project.id,
      name: project.name,
      icon: project.icon,
      items: [],
      href,
      current: pathname === href,
      node: (
        <ProjectNode
          workspace={workspace}
          project={project}
          pathname={pathname}
          marker={
            sourceShell.attention.has(project.id) ? (
              <SourceAttention workspace={ws} project={project} />
            ) : null
          }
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
    ...(favouriteCommand ? [favouriteCommand] : []),
    ...[...nav, ...placeEntries, ...(sourceShell.place ? [sourceShell.place] : [])].map((item) => ({
      id: `nav-${item.id}`,
      label: item.label,
      group: t('palette.goTo'),
      icon: item.icon,
      keywords: 'keywords' in item ? item.keywords : undefined,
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
      icon: project.icon ? (
        <Avatar name={project.name} icon={project.icon} size="xs" shape="square" decorative />
      ) : (
        <FolderClosed aria-hidden />
      ),
      href: project.href,
      onSelect: () => void navigate(project.href!),
    })),
    ...workspaces
      .filter((item) => item.id !== workspace.id)
      .map((item) => ({
        id: `workspace-${item.id}`,
        label: tShell('palette.switchTo', { name: label(item) }),
        group: tShell('palette.workspaces'),
        icon: <Avatar name={label(item)} icon={item.icon} size="xs" shape="square" decorative />,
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

  // The account row in the sidebar, and its sheet on a phone. Settings, one place for
  // everyone (⌘,), opens on the settings of where the person is.
  const account = {
    user: {
      name: me.user.name,
      userId: me.user.id,
      role: isPersonal ? me.user.email : t(`roles.${workspace.role}`),
    },
    onOpenSettings: openSettings,
    onSignOut: doSignOut,
  }

  return (
    <ShellPageContext.Provider value={pageValue}>
      <FavouritesProvider value={favourites}>
        <SidebarArrangementProvider
          workspace={workspace}
          sections={withConversations ? SECTIONS : PERSONAL_SECTIONS}
          tools={toolEntries}
          toolsSettled={instance.isSuccess && projects.isSuccess}
          canDrag={!phone}
          customisable={!guest}
        >
          <AppShell
            commands={guest ? commands.filter((item) => GUEST_COMMANDS.test(item.id)) : commands}
            paletteSearch={guest ? GuestPaletteSearch : ShellPaletteSearch}
            sidebarCollapsed={sidebarCollapsed}
            onSidebarCollapsedChange={setSidebarCollapsed}
            sidebar={
              inSettings ? (
                <SettingsSidebar appWorkspace={workspace} />
              ) : (
                <Sidebar
                  workspace={{ id: workspace.id, name: workspaceName, icon: workspace.icon }}
                  workspaces={workspaces.map((item) => ({
                    id: item.id,
                    name: label(item),
                    icon: item.icon,
                  }))}
                  onWorkspaceSelect={(id) => {
                    const target = workspaces.find((item) => item.id === id)
                    if (target) void navigate(paths.workspace(target.slug))
                  }}
                  onCreateWorkspace={() => setCreatingWorkspace(true)}
                  nav={nav}
                  conversations={
                    withConversations ? <ConversationsSection workspace={workspace} /> : undefined
                  }
                  favourites={
                    favourites?.list?.length || favourites?.failed ? (
                      <FavouritesSection workspace={workspace} />
                    ) : undefined
                  }
                  allProjects={{
                    href: placePaths.allProjects(ws),
                    current: isAllProjectsCurrent(pathname, ws),
                    count: reviews ? reviewCount : undefined,
                  }}
                  projects={sidebarProjects}
                  onCreateProject={
                    isAdminRole(workspace.role) ? () => setCreatingProject(true) : undefined
                  }
                  projectsLoading={projects.isPending}
                  conversationsOnly={guest}
                  {...account}
                  more={<MoreGroup workspaceSlug={ws} />}
                />
              )
            }
            topBar={
              <TopBar
                breadcrumb={crumbs.length ? crumbs : [{ label: workspaceName }]}
                back={<span ref={setBackSlot} className="contents" />}
                levelControl={<span ref={setLevelSlot} className="contents" />}
                presence={<span ref={setPresenceSlot} className="contents" />}
                star={<FavouriteStar target={onScreen} name={onScreenName} />}
                actions={<span ref={setActionsSlot} className="contents" />}
                bell={<NotificationBell workspace={workspace} />}
              />
            }
          >
            <CloseDrawerOnNavigate pathname={pathname} />
            <UserMenuSheet {...account} />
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
        </SidebarArrangementProvider>
      </FavouritesProvider>
      <CreateWorkspaceDialog open={creatingWorkspace} onOpenChange={setCreatingWorkspace} />
      <CreateProjectDialog
        workspace={workspace}
        workspaceLabel={workspaceName}
        open={creatingProject}
        onOpenChange={setCreatingProject}
      />
      {captureShell.dialog}
      {/* In a personal workspace too: it keeps the conversations of other workspaces live. */}
      <ConversationsRuntime workspace={workspace} />
      <PhotoDirectory workspace={isPersonal ? undefined : workspace} />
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
