import {
  FolderClosed,
  Inbox,
  ListChecks,
  FilePlus,
  Hash,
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
import { Suspense, useCallback, useEffect, useMemo, useState } from 'react'
import { lazyWithRecovery } from '@/components/LazyLoad'
import { useTranslation } from 'react-i18next'
import { Outlet, useLocation, useNavigate, useParams } from 'react-router'
import { OfflineLine } from '@/features/app/OfflineLine'
import { HalfControls } from '@/features/beside/HalfControls'
import { onTold, restoreBeside, tell } from '@/features/beside/store'
import { useBesideFrame } from '@/features/beside/useBesideFrame'
import { useHalfCommands } from '@/features/beside/useHalfCommands'
import { framed } from '@/lib/frame'
import { useNavigationIntent } from '@/app/useNavigationIntent'
import { errorMessage } from '@/api/errors'
import { isAdminRole, mayDo, useInstance, useMe, useProjects } from '@/api/hooks'
import type { Me, Workspace } from '@/api/hooks'
import { useSignOut } from '@/api/session'
import { Avatar } from '@/components/ui/Avatar'
import { Kbd, modKeyLabel } from '@/components/ui/Kbd'
import { useAskShortcut } from '@/features/ask/shortcut'
import { useInboxCounts } from '@/features/inbox/api'
import { useContradictionCount } from '@/features/review/contradictions'
import { InboxProvider } from '@/features/inbox/InboxProvider'
import { useRoutingCount } from '@/features/inbox/Routing'
import { openQuickCapture } from '@/features/capture/events'
import { useCaptureShell } from '@/features/capture/useCaptureShell'
import { ConversationsRuntime } from '@/features/conversations/ConversationsRuntime'
import { PhotoDirectory } from '@/features/account/avatar/PhotoDirectory'
import { withConversations } from '@/features/conversations/PaletteConversations'
import { useGlobalThread } from '@/features/conversations/global/api'
import { useSidebarContents } from '@/features/sidebar/navigation'
import { ConversationsSection } from '@/features/conversations/sidebar/ConversationsSection'
import { useSidebarConversations } from '@/features/conversations/sidebar/useSidebarConversations'
import { SidebarMessages } from '@/features/sidebar/SidebarMessages'
import { CreateDestination, createWorkspaces } from '@/features/sidebar/CreateDestination'
import type { CreateKind } from '@/features/sidebar/CreateDestination'
import { useConversationCommands } from '@/features/conversations/useConversationCommands'
import { ActivityDock } from '@/features/files/ActivityDock'
import { useImportCommands } from '@/features/imports/useImportCommands'
import { useAutomationShell } from '@/features/automations/useAutomationShell'
import { ProjectPageTree } from '@/features/pages/tree/ProjectPageTree'
import type { GalleryRequest } from '@/features/pages/templates/TemplateGallery'
import type { OpenGallery } from '@/features/pages/templates/galleryContext'
import { usePageCommands } from '@/features/pages/usePageCommands'
import { CreateProjectDialog } from '@/features/projects/CreateProjectDialog'
import { UserMenuSheet } from '@/features/account/status/UserMenu'
import { useDraftSync } from '@/features/conversations/composer/draftSync'
import { useSyncTextSize } from '@/features/account/textSize'
import { useGoogleReturn } from '@/features/google/useGoogleReturn'
import { useSyncLanguage } from '@/features/account/useSyncLanguage'
import { useSyncTimeZone } from '@/features/account/useSyncTimeZone'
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
import { FavouritesSection, MixedFavourites } from '@/features/sidebar/FavouritesSection'
import { MoreGroup } from '@/features/sidebar/MoreGroup'
import { isAllProjectsCurrent, placePaths } from '@/features/sidebar/places'
import { isCurrentTool, usePlaceEntries, useToolEntries } from '@/features/sidebar/registry'
import { SourceAttention } from '@/features/sources/SourceAttention'
import { useSourceShell } from '@/features/sources/useSourceShell'
import { BoardIcon } from '@/features/whiteboards/BoardIcon'
import { useWhiteboardCreator } from '@/features/whiteboards/useWhiteboardActions'
import { useWhiteboardCommands } from '@/features/whiteboards/useWhiteboardCommands'
import { paths, rememberWorkspace } from '@/lib/paths'
import { useActiveHistoryWorkspace } from '@/lib/historyOwner'
import { rememberRecentWorkspace } from '@/features/settings/shell/memory'
import { SettingsSidebar } from '@/features/settings/shell/SettingsIndex'
import { useSettingsShortcut } from '@/features/settings/shell/shortcut'
import { useToast } from '@/lib/toast'
import { useLayout } from '@/lib/layout'
import { AppShell } from './AppShell'
import { BottomBar } from './BottomBar'
import type { PaletteCommand, PaletteSearchProps } from './CommandPalette'
import { CreateWorkspaceDialog } from './CreateWorkspaceDialog'
import { landingWorkspace } from './landing'
import { NotFoundPage } from './NotFoundPage'
import { Sidebar } from './Sidebar'
import { SidebarRail } from './SidebarRail'
import type { SidebarNavItem, SidebarProject } from './Sidebar'
import { GuestGate } from '@/features/guests/GuestGate'
import { isGuest } from '@/features/guests/access'
import { SharedWithMe } from '@/features/grants/SharedWithMe'
import { useHomeSync } from '@/features/home/sync'
import { SwitcherServers, useServersWaiting } from '@/features/linked/SwitcherServers'
import { useNotificationCounts } from '@/features/notifications/api'
import { NotificationBell } from '@/features/notifications/NotificationBell'
import { workspaceTabs } from '@/features/projects/tabs'
import { useReviewCount } from '@/features/review/api'
import { TopBar } from './TopBar'
import type { Crumb } from './TopBar'
import { useShell } from './ShellContext'
import {
  readSoloSidebar,
  sidebarModeKey,
  useSidebarCollapsed,
  useSidebarShortcut,
} from './sidebarPreference'
import { ShellPageContext } from './WorkspaceContext'
import type { ShellPageValue, TopBarSlots } from './WorkspaceContext'
import { useWorkspaceLabel } from './workspaceLabel'

// Sources live in their projects: a layout saved before may still name the section, and it is
// left out with everything else that no longer exists.
const SECTIONS: SectionKey[] = SECTION_KEYS.filter((key) => key !== 'sources')

const TemplateGallery = lazyWithRecovery(() =>
  import('@/features/pages/templates/TemplateGallery').then(({ TemplateGallery }) => ({
    default: TemplateGallery,
  })),
)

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
export function ShellLayout({ preloadRoute }: { preloadRoute: (path: string) => void }) {
  const me = useMe().data
  // A session can end while the router is still rendering the signed-in route.
  return me ? <SignedInShell key={me.user.id} me={me} preloadRoute={preloadRoute} /> : null
}

const toggleFirstSidebar = () => tell({ type: 'sidebar' })

function SignedInShell({ me, preloadRoute }: { me: Me; preloadRoute: (path: string) => void }) {
  useNavigationIntent(preloadRoute)
  // Before the shell draws, so a reload shows both halves at once.
  useState(() => restoreBeside(me.user.id))
  const { t } = useTranslation()
  const { t: tTasks } = useTranslation('tasks')
  const { t: ts } = useTranslation('sidebar')
  const { t: tShell } = useTranslation('shell')
  const { t: tWhiteboards } = useTranslation('whiteboards')
  const { t: tFiles } = useTranslation('files')
  const { workspace: slug, conversationId } = useParams()
  const navigate = useNavigate()
  const { pathname } = useLocation()
  const notify = useToast()
  const label = useWorkspaceLabel()
  const signOut = useSignOut()
  useSyncLanguage()
  useSyncTimeZone()
  useDraftSync()
  useSyncTextSize()
  // Coming back from connecting a Google account, wherever it was started.
  useGoogleReturn()
  // Home caches stay current while the person is elsewhere, so going back never shows stale rows.
  useHomeSync(me.user.id)
  const [creatingWorkspace, setCreatingWorkspace] = useState(false)
  const [creatingProject, setCreatingProject] = useState(false)
  const [crumbs, setCrumbs] = useState<Crumb[]>([])
  const [workspaceCrumb, setWorkspaceCrumb] = useState(true)
  const [backSlot, setBackSlot] = useState<HTMLElement | null>(null)
  const [levelSlot, setLevelSlot] = useState<HTMLElement | null>(null)
  const [presenceSlot, setPresenceSlot] = useState<HTMLElement | null>(null)
  const [actionsSlot, setActionsSlot] = useState<HTMLElement | null>(null)

  const { workspaces } = me
  const legacyThread =
    /^\/w\/[^/]+\/c\/[^/]+(?:\/t\/[^/]+)?\/?$/.test(pathname) &&
    !/\/c\/(unread|threads|scheduled|saved)\/?$/.test(pathname)
  const fromUrl = slug && !legacyThread ? workspaces.find((item) => item.slug === slug) : undefined
  const workspace: Workspace | undefined = fromUrl ?? landingWorkspace(workspaces)
  useActiveHistoryWorkspace(workspace?.id)
  const inMessages = pathname.startsWith('/messages/')
  const messageThread = useGlobalThread(inMessages ? conversationId : undefined)
  const controlWorkspace =
    fromUrl ?? workspaces.find((item) => item.id === messageThread.data?.target.workspace_id)
  const modeKey = sidebarModeKey(me.user.id)
  const [{ solo }, setMode] = useState(() => ({ solo: readSoloSidebar(me.user.id) }))
  const selectMode = useCallback(
    (id: string, stay = false) => {
      const target = workspaces.find((w) => w.id === id)
      if (id !== 'all' && !target) return
      if (target && stay) {
        rememberWorkspace(target.slug)
        rememberRecentWorkspace(target.slug)
      }
      setMode({ solo: Boolean(target) })
      try {
        localStorage.setItem(modeKey, target ? 'solo' : 'all')
      } catch {
        /* Storage is optional. */
      }
      if (target && !stay) {
        const destination =
          [paths.projects, paths.inbox, paths.tasks].find(
            (path) => workspace && pathname.replace(/\/$/, '') === path(workspace.slug),
          ) ?? paths.workspace
        void navigate(destination(target.slug))
      }
    },
    [workspaces, modeKey, navigate, workspace, pathname],
  )
  const contents = useSidebarContents(
    workspaces,
    me.user.id,
    solo ? workspace?.id : undefined,
    (inMessages || legacyThread) && conversationId && /^[0-9a-f-]{36}$/i.test(conversationId)
      ? conversationId
      : undefined,
  )
  const navigationWorkspace = solo
    ? workspace
    : (workspaces.find((w) => w.role !== 'guest' && w.kind === 'company') ??
      workspaces.find((w) => w.role !== 'guest') ??
      workspace)
  const scope = solo ? workspace?.id : 'all'
  const [destination, setDestination] = useState<CreateKind | null>(null)
  const allowedKinds = (['page', 'project', 'channel'] as const).filter(
    (kind) =>
      createWorkspaces(kind, solo && workspace ? [workspace] : workspaces, contents.projects)
        .length,
  )
  const recentKey = 'syna.sidebar.recent.' + me.user.id
  const [recents, setRecents] = useState<string[]>(() => {
    try {
      const value: unknown = JSON.parse(localStorage.getItem(recentKey) ?? '[]')
      return Array.isArray(value) ? value.filter((id): id is string => typeof id === 'string') : []
    } catch {
      return []
    }
  })
  const projectSlug = /^\/w\/[^/]+\/p\/([^/]+)/.exec(pathname)?.[1]
  const openProject = contents.projects.find(
    (p) => p.workspace_id === workspace?.id && p.slug === projectSlug,
  )?.id
  if (openProject && recents[0] !== openProject) {
    setRecents([openProject, ...recents.filter((id) => id !== openProject)].slice(0, 100))
  }
  useEffect(() => {
    try {
      localStorage.setItem(recentKey, JSON.stringify(recents))
    } catch {
      /* Storage is optional. */
    }
  }, [recentKey, recents])
  const unknownWorkspace = Boolean(slug) && !fromUrl && !legacyThread

  useBesideFrame(me.user.id, crumbs.at(-1)?.label ?? '')

  useEffect(() => {
    // Where the app starts next time is what the first half shows.
    if (!fromUrl || framed) return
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
  const firstCreateKind = allowedKinds[0]
  const showAllWorkspaces = useCallback(() => selectMode('all'), [selectMode])
  const [gallery, setGallery] = useState<GalleryRequest | null>(null)
  const openGallery = useCallback<OpenGallery>(
    (kind, project, parent) => {
      requestAnimationFrame(() => setGallery({ kind, project, parent }))
    },
    [setGallery],
  )
  const pageValue = useMemo<ShellPageValue | null>(
    () =>
      workspace
        ? {
            workspace,
            setTitle,
            setWorkspaceCrumb,
            topBarSlots,
            allWorkspaces: !solo,
            requestCreate: setDestination,
            firstCreateKind,
            showAllWorkspaces,
            selectWorkspace: selectMode,
            openGallery,
          }
        : null,
    [
      workspace,
      setTitle,
      topBarSlots,
      solo,
      setDestination,
      firstCreateKind,
      showAllWorkspaces,
      selectMode,
      openGallery,
    ],
  )

  const projects = useProjects(workspace?.id)
  // What waits for review across the workspace, on the "All projects" row, for those who review.
  const reviews =
    solo && Boolean(workspace) && workspaceTabs(workspace!, projects.data ?? []).includes('review')
  const reviewCount = useReviewCount(workspace?.id ?? '', undefined, reviews).data
  const instance = useInstance()
  const [paletteOpen, setPaletteOpen] = useState(false)
  const pageCommands = usePageCommands(workspace, pathname, openGallery, paletteOpen)
  const sourceShell = useSourceShell(workspace, pathname)
  const whiteboardCommands = useWhiteboardCommands(workspace, pathname, paletteOpen)
  const whiteboards = useWhiteboardCreator(workspace)
  const importCommands = useImportCommands(workspace, pathname)
  const askWorkspace = workspace?.role === 'guest' ? navigationWorkspace : workspace
  useAskShortcut(askWorkspace?.slug, !solo)
  const automationShell = useAutomationShell(workspace, pathname)
  const captureShell = useCaptureShell()
  const inboxCounts = useInboxCounts()
  const scopedCounts = inboxCounts.filter((row) => !solo || row.workspace_id === workspace?.id)
  // Open contradictions are in the inbox too, counted apart from its entries: for members,
  // a guest does not review facts.
  const guestHere = solo && workspace?.role === 'guest'
  const pairs = useContradictionCount(solo ? workspace?.id : undefined, undefined, !guestHere)
  const pairCount = guestHere ? 0 : (pairs.data ?? 0)
  // Items to sort and rules to accept, for those who administer a workspace.
  const routingCount = useRoutingCount(
    me.workspaces.some((item) => isAdminRole(item.role)),
    solo ? workspace?.id : undefined,
  )
  const inboxCount =
    scopedCounts.reduce((sum, row) => sum + row.count, 0) + pairCount + routingCount
  const notifications = useNotificationCounts()
  const serversWaiting = useServersWaiting()
  // A personal preference: the column the sidebar takes can be given back to the page.
  const layout = useLayout()
  const phone = layout === 'phone'
  const [sidebarCollapsed, setSidebarCollapsed] = useSidebarCollapsed(me.user.id)
  const toggleSidebar = useCallback(
    () => setSidebarCollapsed(!sidebarCollapsed),
    [sidebarCollapsed, setSidebarCollapsed],
  )
  useEffect(
    () => (framed ? undefined : onTold(({ type }) => type === 'sidebar' && toggleSidebar())),
    [toggleSidebar],
  )
  useSidebarShortcut(framed || layout === 'full', framed ? toggleFirstSidebar : toggleSidebar)
  const soloConversations = useSidebarConversations(solo ? workspace : undefined, me.user.id)
  const halfCommands = useHalfCommands()
  const conversationCommands = useConversationCommands(workspace)
  const toolWorkspace =
    (solo || workspace?.role !== 'guest' ? workspace : navigationWorkspace)?.slug ?? ''
  const toolEntries = useToolEntries(navigationWorkspace, {
    capture: {
      href: paths.inbox(toolWorkspace),
      id: 'inbox',
      label: ts('inbox'),
      icon: <Inbox aria-hidden />,
      exact: true,
      count: inboxCount || undefined,
      countLabel: ts('inboxCount', {
        count: inboxCount,
        captures: scopedCounts.reduce((sum, row) => sum + row.captures, 0),
      }),
    },
    tasks: {
      id: 'tasks',
      href: paths.tasks(toolWorkspace),
      label: tTasks('title'),
      icon: <ListChecks aria-hidden />,
      exact: true,
      count: scopedCounts.reduce((sum, row) => sum + row.tasks, 0) || undefined,
    },
  })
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
    return <NotFoundPage standalone />
  }

  const ws = workspace.slug
  const isPersonal = workspace.kind === 'personal'
  const guest = isGuest(workspace)
  const guestSidebar = isGuest(navigationWorkspace)
  const navWs = navigationWorkspace?.slug ?? ws
  const createCommands: PaletteCommand[] = !solo
    ? allowedKinds
        .filter((kind) => kind !== 'project')
        .map((kind) => ({
          id: kind === 'page' ? 'page-new' : 'conversations-new-channel',
          label: ts(kind === 'page' ? 'create.pageAction' : 'create.channelAction'),
          group: tShell('palette.create'),
          icon: kind === 'page' ? <FilePlus /> : <Hash />,
          onSelect: () => setDestination(kind),
        }))
    : []

  const nav: SidebarNavItem[] = toolEntries.map((entry) => {
    const href = entry.id === 'ask' && askWorkspace ? paths.ask(askWorkspace.slug) : entry.href
    return {
      ...entry,
      href: !solo && entry.id === 'ask' ? href + '?scope=all' : href,
      current: isCurrentTool({ ...entry, href }, pathname),
    }
  })

  const sidebarProjects: SidebarProject[] = contents.projects.map((project) => {
    const home = workspaces.find((w) => w.id === project.workspace_id)!
    const href = paths.project(home.slug, project.slug)
    const recent = recents.includes(project.id) ? recents.length - recents.indexOf(project.id) : 0
    if (!solo)
      return {
        id: project.id,
        name: project.name,
        workspaceName: label(home),
        workspaceId: home.id,
        icon: home.icon,
        items: [],
        href,
        current: pathname === href || pathname.startsWith(href + '/'),
        recent,
        marker:
          home.id === workspace?.id && sourceShell.attention.has(project.id) ? (
            <SourceAttention workspace={home.slug} project={project} />
          ) : null,
        // Opens like in a single workspace: its pages and boards unfold under it, with the
        // project's own icon.
        node: (
          <ProjectPageTree
            workspace={home}
            project={project}
            pathname={pathname}
            marker={
              home.id === workspace?.id && sourceShell.attention.has(project.id) ? (
                <SourceAttention workspace={home.slug} project={project} />
              ) : null
            }
          />
        ),
      }

    return {
      id: project.id,
      name: project.name,
      icon: project.icon,
      recent,
      items: [],
      href,
      current: pathname === href,
      node: (
        <ProjectPageTree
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
        />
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
      onSelect: (search) => {
        const query = new URLSearchParams()
        if (!solo) query.set('scope', 'all')
        if (search) query.set('q', search)
        void navigate(
          paths.ask(askWorkspace?.slug ?? ws) + (query.size ? '?' + query.toString() : ''),
        )
      },
    },
    ...(layout !== 'full'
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
    ...halfCommands,
    ...createCommands,
    ...conversationCommands.filter((c) => solo || c.id !== 'conversations-new-channel'),
    ...pageCommands.filter((c) => solo || c.id !== 'page-new'),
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
        onSelect: () => selectMode(item.id),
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
      role: !solo
        ? ts('workspaceCount', { count: workspaces.length })
        : isPersonal
          ? me.user.email
          : t(`roles.${workspace.role}`),
    },
    onOpenSettings: openSettings,
    onSignOut: doSignOut,
  }

  const sidebarWorkspace = solo
    ? { id: workspace.id, name: workspaceName, icon: workspace.icon }
    : { id: 'all', name: ts('allSpaces') }
  // As in the sidebar: one workspace's conversations, or those of all of them.
  const chat = {
    href: solo ? paths.conversations(ws) : paths.allMessages(),
    count: contents.threads.filter((thread) => thread.unread > 0).length,
  }

  return (
    <ShellPageContext.Provider value={pageValue}>
      <FavouritesProvider value={favourites}>
        <SidebarArrangementProvider
          projectLabels={sidebarProjects}
          mixedProjects={
            solo ? undefined : { items: contents.projects, complete: contents.complete }
          }
          workspace={workspace}
          conversations={soloConversations.data}
          sections={SECTIONS}
          tools={toolEntries}
          toolsSettled={instance.isSuccess && projects.isSuccess}
          canDrag={!phone}
          customisable={!guestSidebar}
        >
          <AppShell
            userId={me.user.id}
            commands={guest ? commands.filter((item) => GUEST_COMMANDS.test(item.id)) : commands}
            onPaletteOpenChange={setPaletteOpen}
            paletteSearch={guest ? GuestPaletteSearch : ShellPaletteSearch}
            sidebarCollapsed={sidebarCollapsed}
            onSidebarCollapsedChange={setSidebarCollapsed}
            sidebar={
              inSettings ? (
                <SettingsSidebar appWorkspace={workspace} />
              ) : (
                <Sidebar
                  key={scope}
                  unified
                  workspace={sidebarWorkspace}
                  onCreate={allowedKinds[0] ? () => setDestination(allowedKinds[0]!) : undefined}
                  workspaces={workspaces.map((item) => ({
                    id: item.id,
                    name: label(item),
                    icon: item.icon,
                    waiting:
                      contents.waiting.has(item.id) ||
                      Boolean(
                        notifications.isSuccess &&
                        notifications.data.workspaces.some(
                          (w) => w.workspace_id === item.id && w.unread > 0,
                        ),
                      ) ||
                      inboxCounts.some((row) => row.count && row.workspace_id === item.id),
                  }))}
                  onWorkspaceSelect={selectMode}
                  onCreateWorkspace={() => setCreatingWorkspace(true)}
                  otherServers={<SwitcherServers />}
                  serversWaiting={serversWaiting}
                  nav={nav}
                  conversations={
                    solo ? (
                      <ConversationsSection
                        workspace={workspace}
                        conversations={soloConversations}
                      />
                    ) : (
                      <SidebarMessages
                        workspace={
                          workspace.kind === 'company'
                            ? workspace
                            : (navigationWorkspace ?? workspace)
                        }
                        workspaces={workspaces}
                        scope={scope ?? workspace.id}
                        me={me.user.id}
                      />
                    )
                  }
                  favourites={
                    !solo ? (
                      contents.favourites.length ? (
                        <MixedFavourites items={contents.favourites} />
                      ) : undefined
                    ) : contents.favourites.length || favourites?.failed ? (
                      <FavouritesSection
                        workspace={workspace}
                        visible={contents.favourites.map((f) => f.item)}
                      />
                    ) : undefined
                  }
                  allProjects={{
                    href: placePaths.allProjects(navWs),
                    current: isAllProjectsCurrent(pathname, navWs),
                    count: solo && reviews ? reviewCount : undefined,
                  }}
                  projects={sidebarProjects}
                  onCreateProject={
                    solo
                      ? mayDo(workspace, 'create_projects')
                        ? () => setCreatingProject(true)
                        : undefined
                      : allowedKinds.includes('project')
                        ? () => setDestination('project')
                        : undefined
                  }
                  projectsLoading={contents.pending && !contents.projects.length}
                  projectError={contents.failed ? contents.retry : undefined}
                  projectOrderReady={contents.complete}
                  projectCount={contents.complete ? contents.projects.length : undefined}
                  conversationsOnly={guestSidebar}
                  shared={
                    <SharedWithMe
                      workspaces={workspaces}
                      only={solo ? workspace.id : undefined}
                      className={guestSidebar ? 'mb-4' : 'mt-4'}
                    />
                  }
                  {...account}
                  more={<MoreGroup workspaceSlug={ws} />}
                />
              )
            }
            // Settings keep their index beside them, as long as it fits.
            rail={
              inSettings ? undefined : (
                <SidebarRail
                  workspace={sidebarWorkspace}
                  nav={nav}
                  chat={{
                    ...chat,
                    current:
                      pathname.startsWith('/messages') || /^\/w\/[^/]+\/c(\/|$)/.test(pathname),
                  }}
                  account={account}
                />
              )
            }
            bottomBar={
              <BottomBar
                home={guestSidebar ? undefined : paths.workspace(navWs)}
                search={guest ? undefined : paths.search(ws)}
                onCapture={guest ? undefined : openQuickCapture}
                chat={chat.href}
                unreadChats={chat.count}
                notifications={paths.notifications(ws)}
              />
            }
            notice={<OfflineLine />}
            topBar={
              <TopBar
                workspace={sidebarWorkspace}
                home={pathname.replace(/\/$/, '') === paths.workspace(ws)}
                workspaceControl={
                  !framed &&
                  controlWorkspace &&
                  workspaceCrumb && (
                    <button
                      title={ts('solo', { name: label(controlWorkspace) })}
                      aria-label={ts('solo', { name: label(controlWorkspace) })}
                      onClick={() => selectMode(controlWorkspace.id, true)}
                      className="flex shrink-0 items-center gap-1 rounded-sm px-1 text-xs text-fg-muted hover:bg-glass-hover"
                    >
                      <Avatar
                        name={label(controlWorkspace)}
                        icon={controlWorkspace.icon}
                        size="xs"
                        shape="square"
                        decorative
                      />
                      <span className="hidden lg:inline">{label(controlWorkspace)}</span>
                    </button>
                  )
                }
                breadcrumb={crumbs.length ? crumbs : [{ label: workspaceName }]}
                back={<span ref={setBackSlot} className="contents" />}
                levelControl={<span ref={setLevelSlot} className="contents" />}
                presence={<span ref={setPresenceSlot} className="contents" />}
                star={<FavouriteStar target={onScreen} name={onScreenName} />}
                actions={<span ref={setActionsSlot} className="contents" />}
                bell={framed ? null : <NotificationBell workspace={workspace} />}
                halves={<HalfControls />}
              />
            }
          >
            <CloseDrawerOnNavigate pathname={pathname} />
            <UserMenuSheet {...account} />
            {/* Inside the shell, so it can keep the end of the page clear; it renders in a portal. */}
            {framed ? null : <ActivityDock />}
            <InboxProvider workspaceId={solo ? workspace.id : undefined}>
              {unknownWorkspace ? (
                <WorkspaceUnavailable slug={slug!} />
              ) : guest ? (
                <GuestGate slug={ws}>
                  <Outlet />
                </GuestGate>
              ) : (
                <Outlet />
              )}
            </InboxProvider>
          </AppShell>
        </SidebarArrangementProvider>
      </FavouritesProvider>
      {destination && (
        <CreateDestination
          initial={destination}
          workspaces={solo ? [workspace] : workspaces}
          projects={contents.projects}
          userId={me.user.id}
          current={workspace}
          onClose={() => setDestination(null)}
        />
      )}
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
      {gallery && gallery.project.workspace_id === workspace.id ? (
        <Suspense fallback={null}>
          <TemplateGallery
            workspace={workspace}
            request={gallery}
            onClose={() => setGallery(null)}
          />
        </Suspense>
      ) : null}
    </ShellPageContext.Provider>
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
