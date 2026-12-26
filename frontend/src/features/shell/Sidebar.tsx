import {
  ArrowDownWideNarrow,
  Layers,
  ListFilter,
  SquarePen,
  ChevronDown,
  ChevronRight,
  ChevronsUpDown,
  FileText,
  FolderTree,
  PanelLeftClose,
  PanelLeftOpen,
  Plus,
  Presentation,
  Search,
  Table2,
} from 'lucide-react'
import { Fragment, useEffect, useRef, useState } from 'react'
import type { DragEvent, ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { Avatar } from '@/components/ui/Avatar'
import type { Identity } from '@/components/ui/Avatar'
import { Count } from '@/components/ui/Badge'
import { IconButton } from '@/components/ui/Button'
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuRadioGroup,
  DropdownMenuRadioItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from '@/components/ui/DropdownMenu'
import { iconSm } from '@/components/ui/icon'
import { Kbd, modKeyLabel } from '@/components/ui/Kbd'
import { MarkTile } from '@/components/ui/Mark'
import { Skeleton } from '@/components/ui/Skeleton'
import {
  ArrangeMenu,
  roomForActions,
  useRowMenu,
  yieldsToActions,
} from '@/features/sidebar/ArrangeMenu'
import { useSidebarArrangement, WithoutArrangement } from '@/features/sidebar/context'
import { useFavouriteActions } from '@/features/sidebar/favouritesApi'
import { FavouriteMenuItem, FavouritesProvider } from '@/features/sidebar/FavouriteControls'
import { useSectionCollapsed } from '@/features/sidebar/collapsed'
import { SECTION_KEYS } from '@/features/sidebar/layout'
import type { SectionKey } from '@/features/sidebar/layout'
import { ArrangeSlot, useArrangeSlot } from '@/features/sidebar/slot'
import { SectionToggle } from '@/features/sidebar/SectionToggle'
import { useSortable } from '@/features/sidebar/sortable'
import { cn } from '@/lib/cn'
import { UserMenu } from '@/features/account/status/UserMenu'
import { useShell } from './ShellContext'

export interface SidebarNavItem {
  id: string
  label: string
  icon: ReactNode
  href: string
  current?: boolean
  count?: number
  /** Spoken in place of the bare number, for example "12 facts waiting". */
  countLabel?: string
  /** Trailing detail when there is no count, such as a keyboard shortcut. */
  hint?: ReactNode
  /** Entries of the same group sit together; a quiet line separates the groups. */
  group?: string
}

export type ProjectItemKind = 'page' | 'database' | 'whiteboard'

export interface SidebarProjectItem {
  id: string
  title: string
  kind: ProjectItemKind
  href: string
  current?: boolean
}

export interface SidebarProject {
  workspaceId?: string
  workspaceName?: string
  recent?: number
  id: string
  name: string
  icon?: string | null
  identity?: Identity
  items: SidebarProjectItem[]
  defaultExpanded?: boolean
  /** The project home. A project without items is a plain link to it. */
  href?: string
  current?: boolean
  /** Replaces the row and the items above with a rendering of its own, such as a page tree. */
  node?: ReactNode
  /** A quiet mark after a plain row, such as a source that needs attention. */
  marker?: ReactNode
}

export interface SidebarWorkspace {
  waiting?: boolean
  id: string
  name: string
  icon?: string | null
  identity?: Identity
}

export interface SidebarUser {
  name: string
  role: string
  identity?: Identity
}

interface SidebarProps {
  unified?: boolean
  onCreate?: () => void
  projectError?: () => void
  projectCount?: number
  projectOrderReady?: boolean
  workspace: SidebarWorkspace
  workspaces?: SidebarWorkspace[]
  onWorkspaceSelect?: (id: string) => void
  onCreateWorkspace?: () => void
  /** Entries of the menu of the workspaces for the other servers of the person. */
  otherServers?: ReactNode
  /** Something unread waits on one of them. */
  serversWaiting?: boolean
  nav: SidebarNavItem[]
  /** A section of its own under the navigation, such as the conversations of the workspace. */
  conversations?: ReactNode
  /** The person's favourites; left out while they have none. */
  favourites?: ReactNode
  /** The first row of Projects: the workspace-wide page with the tabs of every project. */
  allProjects?: { href: string; current: boolean; count?: number }
  projects: SidebarProject[]
  onCreateProject?: () => void
  /** Shows placeholder rows while the projects load. */
  projectsLoading?: boolean
  user: SidebarUser
  onOpenSettings?: () => void
  onSignOut?: () => void
  /** Only the Conversations section, with nothing to arrange (a guest's sidebar). */
  conversationsOnly?: boolean
  /** The pages shared with the person one by one: first of all for a guest. */
  shared?: ReactNode
  /** What the person hid, at the bottom of the list. */
  more?: ReactNode
}

/** The entries of `items` named by `ids`, in that order. */
function pick<T extends { id: string }>(items: T[], ids: string[]): T[] {
  const byId = new Map(items.map((item) => [item.id, item]))
  return ids.flatMap((id) => byId.get(id) ?? [])
}

const KIND_ICONS: Record<ProjectItemKind, typeof FileText> = {
  page: FileText,
  database: Table2,
  whiteboard: Presentation,
}

/** A row of the sidebar on glass: plain fills on hover, the current one lifted. */
export const rowClasses = cn(
  'relative flex h-(--row-height) items-center gap-2 rounded-sm px-2',
  'text-sm font-medium whitespace-nowrap text-fg-muted',
  'transition-colors duration-(--duration-fast) ease-out hover:bg-glass-hover hover:text-fg active:bg-glass-active',
  '[&>svg]:text-fg-subtle [&>svg]:transition-colors',
  'aria-[current=page]:bg-glass-selected aria-[current=page]:font-semibold aria-[current=page]:text-fg aria-[current=page]:shadow-lifted aria-[current=page]:[&>svg]:text-secondary-text',
)

const ghostOnCanvas = 'hover:not-disabled:bg-glass-hover active:not-disabled:bg-glass-active'

export function Sidebar({
  workspace,
  workspaces,
  onWorkspaceSelect,
  onCreateWorkspace,
  otherServers,
  serversWaiting = false,
  unified = false,
  onCreate,
  projectError,
  projectCount,
  projectOrderReady = true,
  nav,
  conversations,
  favourites,
  allProjects,
  projects,
  onCreateProject,
  projectsLoading = false,
  user,
  onOpenSettings,
  onSignOut,
  conversationsOnly = false,
  shared,
  more,
}: SidebarProps) {
  const { t } = useTranslation()
  const { t: tSidebar } = useTranslation('sidebar')
  const { openCommandPalette, canCollapseSidebar, sidebarCollapsed, setSidebarCollapsed } =
    useShell()
  const arranged = useSidebarArrangement()
  // A guest's sidebar is their conversations, and nothing in it is arranged.
  const arranging = conversationsOnly ? null : arranged
  const available = conversationsOnly
    ? (['conversations'] as SectionKey[])
    : SECTION_KEYS.filter(
        (key) =>
          (key !== 'conversations' || conversations) &&
          (key !== 'favourites' || favourites) &&
          // Sources live in their projects, as a tab of each.
          key !== 'sources',
      )
  const sections = arranging
    ? arranging.arrangement.sections.visible.filter((key) => available.includes(key))
    : available
  const tools = arranging ? pick(nav, arranging.arrangement.tools.visible) : nav
  const shownProjects = arranging
    ? pick(projects, arranging.arrangement.projects.visible)
    : projects
  // The quiet groups of the default order; once the person orders entries their way, none.
  const dividers = !arranging || arranging.arrangement.layout.tools.length === 0

  const [filter, setFilter] = useState('')
  const filterRef = useRef<HTMLInputElement>(null)
  useEffect(() => {
    if (!unified) return
    function shortcut(e: KeyboardEvent) {
      if (
        e.defaultPrevented ||
        e.ctrlKey ||
        e.metaKey ||
        e.shiftKey ||
        document.querySelector('[role="dialog"],[role="menu"]') ||
        (e.target instanceof HTMLElement &&
          (e.target.isContentEditable || e.target.closest('input,textarea,select'))) ||
        (document.activeElement instanceof HTMLElement && document.activeElement.isContentEditable)
      )
        return
      const digit = /^Digit([0-9])$/.exec(e.code)?.[1]
      if (e.altKey && digit) {
        const id = digit === '0' ? 'all' : workspaces?.[Number(digit) - 1]?.id
        if (id) {
          e.preventDefault()
          onWorkspaceSelect?.(id)
        }
      } else if (!e.altKey && e.key === '/' && filterRef.current?.getClientRects().length) {
        e.preventDefault()
        filterRef.current.focus()
      } else if (!e.altKey && e.key === 'c' && onCreate) {
        e.preventDefault()
        onCreate()
      }
    }
    window.addEventListener('keydown', shortcut)
    return () => window.removeEventListener('keydown', shortcut)
  }, [unified, workspaces, onWorkspaceSelect, onCreate])
  const needle = filter.trim().toLocaleLowerCase()
  const filtered = shownProjects.filter(
    (p) =>
      !needle || [p.name, p.workspaceName].some((v) => v?.toLocaleLowerCase().includes(needle)),
  )
  // Dragging near the top or bottom edge scrolls the list.
  function scrollNearEdges(event: DragEvent<HTMLDivElement>) {
    const box = event.currentTarget.getBoundingClientRect()
    const edge = 40
    if (event.clientY < box.top + edge) event.currentTarget.scrollBy({ top: -14 })
    else if (event.clientY > box.bottom - edge) event.currentTarget.scrollBy({ top: 14 })
  }

  return (
    <div data-navigation-intent className="flex min-h-0 flex-1 flex-col">
      <div className="grid gap-1.5 px-2 pt-2 pb-1.5">
        <div className="flex items-center gap-1">
          <div className="min-w-0 flex-1">
            <WorkspaceSwitcher
              unified={unified}
              projectCount={projectCount}
              workspace={workspace}
              workspaces={workspaces ?? [workspace]}
              onSelect={onWorkspaceSelect}
              onCreate={onCreateWorkspace}
              otherServers={otherServers}
              serversWaiting={serversWaiting}
            />
          </div>
          {onCreate && (
            <IconButton
              label={tSidebar('create.title')}
              shortcut="C"
              icon={<SquarePen aria-hidden />}
              onClick={onCreate}
            />
          )}
          {canCollapseSidebar ? (
            // Floating in while collapsed, the same control keeps the sidebar open instead.
            <IconButton
              label={sidebarCollapsed ? t('shell.keepSidebar') : t('shell.hideSidebar')}
              shortcut={`${modKeyLabel()}\\`}
              icon={
                sidebarCollapsed ? <PanelLeftOpen aria-hidden /> : <PanelLeftClose aria-hidden />
              }
              onClick={() => setSidebarCollapsed(!sidebarCollapsed)}
              className={ghostOnCanvas}
            />
          ) : null}
        </div>

        <button
          type="button"
          onClick={openCommandPalette}
          className={cn(
            'flex h-(--control-md) w-full cursor-pointer items-center gap-2 rounded-sm bg-glass-control pr-1.5 pl-2 shadow-[inset_0_0_0_1px_var(--glass-border)]',
            'text-left text-sm text-fg-subtle transition-colors duration-(--duration-fast) ease-out hover:bg-glass-selected hover:text-fg-muted',
          )}
        >
          <Search aria-hidden />
          <span className="flex-1">{t('shell.search')}</span>
          <Kbd>{modKeyLabel()}K</Kbd>
        </button>
        {unified && workspace.id !== 'all' && (
          <button
            className="flex min-w-0 items-center gap-2 rounded-sm bg-glass-selected px-2 py-1 text-xs whitespace-nowrap text-secondary-text"
            onClick={() => onWorkspaceSelect?.('all')}
          >
            <span className="min-w-0 flex-1 truncate text-left">
              {tSidebar('solo', { name: workspace.name })}
            </span>
            <span className="flex shrink-0 items-center gap-1">
              {tSidebar('allSpaces')} <Kbd>⌥0</Kbd>
            </span>
          </button>
        )}
      </div>

      {/* Vertical only: a row never widens the list, its label truncates instead. */}
      <div
        onDragOver={scrollNearEdges}
        className="min-h-0 flex-1 overflow-x-hidden overflow-y-auto px-2 pt-1 pb-3"
      >
        {/* The person's own order arrives first: never the default order, then a jump. */}
        {arranging?.status === 'pending' ? (
          <div aria-busy className="grid gap-3 px-2 py-2">
            <span className="sr-only">{t('ui.loading')}</span>
            <Skeleton className="w-3/4" />
            <Skeleton className="w-1/2" />
            <Skeleton className="w-2/3" />
          </div>
        ) : null}
        {conversationsOnly && shared}
        {(arranging?.status === 'pending' ? [] : sections).map((key, index) => (
          <SectionBlock
            key={key}
            id={key}
            first={index === 0}
            custom={key === 'conversations' || key === 'favourites'}
            headless={key === 'tools'}
            workspaceId={workspace.id}
            // Folded, Projects still says what waits for review.
            badge={
              key === 'projects' && allProjects?.count ? (
                <ReviewWaiting count={allProjects.count} />
              ) : null
            }
            tools={
              key === 'projects' &&
              unified &&
              arranging && (
                <DropdownMenu>
                  <DropdownMenuTrigger asChild>
                    <IconButton
                      size="xs"
                      disabled={!projectOrderReady}
                      label={tSidebar('sort.title')}
                      icon={<ArrowDownWideNarrow aria-hidden />}
                    />
                  </DropdownMenuTrigger>
                  <DropdownMenuContent align="start">
                    <DropdownMenuLabel>{tSidebar('sort.title')}</DropdownMenuLabel>
                    {(['name', 'workspace', 'recent'] as const).map((k) => (
                      <DropdownMenuItem key={k} onSelect={() => arranging.orderProjects(k)}>
                        {tSidebar(`sort.${k}`)}
                      </DropdownMenuItem>
                    ))}
                    <p className="max-w-52 px-2 py-1 text-xs text-fg-muted">
                      {tSidebar('sort.note', { scope: workspace.name })}
                    </p>
                  </DropdownMenuContent>
                </DropdownMenu>
              )
            }
            title={t('shell.projects')}
            actionLabel={t('shell.newProject')}
            onAction={key === 'projects' ? onCreateProject : undefined}
          >
            {key === 'tools' ? (
              <nav aria-label={t('shell.nav')} className="grid gap-px">
                {tools.map((item, index) => (
                  <Fragment key={item.id}>
                    {dividers && index > 0 && tools[index - 1]!.group !== item.group ? (
                      <div aria-hidden className="mx-2 my-1.5 h-px bg-glass-divider" />
                    ) : null}
                    <NavRow item={item} />
                  </Fragment>
                ))}
              </nav>
            ) : key === 'favourites' ? (
              favourites
            ) : key === 'conversations' ? (
              conversationsOnly ? (
                <WithoutArrangement>{conversations}</WithoutArrangement>
              ) : (
                conversations
              )
            ) : key === 'projects' ? (
              <div className="grid gap-px">
                {allProjects ? (
                  <AllProjectsRow {...allProjects} projectCount={projectCount} />
                ) : null}
                {unified && (
                  <label className="mx-1 my-1 flex items-center gap-1 rounded-sm bg-glass-control px-2 py-1 text-xs text-fg-muted">
                    <ListFilter aria-hidden className={iconSm} />
                    <input
                      type="search"
                      className="min-w-0 flex-1"
                      ref={filterRef}
                      aria-label={tSidebar('filter')}
                      placeholder={tSidebar('filter')}
                      value={filter}
                      onChange={(e) => setFilter(e.target.value)}
                    />
                    <Kbd>/</Kbd>
                  </label>
                )}
                {projectError && (
                  <button className="text-xs text-fg-muted" onClick={projectError}>
                    {tSidebar('projectRetry')}
                  </button>
                )}
                {needle && !filtered.length && !projectsLoading && !projectError && (
                  <p className="px-2 text-xs text-fg-subtle">{tSidebar('noMatches', { filter })}</p>
                )}
                {arranging?.arrangement.projects.allHidden ? (
                  <p className="px-2 py-1 text-xs text-fg-subtle">{tSidebar('allHidden')}</p>
                ) : null}
                {projectsLoading ? (
                  <div aria-busy className="grid gap-3 px-2 py-2">
                    <span className="sr-only">{t('ui.loading')}</span>
                    <Skeleton className="w-3/4" />
                    <Skeleton className="w-1/2" />
                  </div>
                ) : (
                  filtered.map((project) => (
                    <ProjectSlot
                      key={project.id}
                      project={project}
                      ready={projectOrderReady}
                      onSolo={onWorkspaceSelect}
                    />
                  ))
                )}
              </div>
            ) : null}
          </SectionBlock>
        ))}
        {conversationsOnly || arranging?.status === 'pending' ? null : (
          <>
            {shared}
            {more}
          </>
        )}
      </div>

      <UserMenu user={user} onOpenSettings={onOpenSettings} onSignOut={onSignOut} />
    </div>
  )
}

function WorkspaceSwitcher({
  projectCount,
  unified,
  workspace,
  workspaces,
  onSelect,
  onCreate,
  otherServers,
  serversWaiting,
}: {
  projectCount?: number
  unified: boolean
  workspace: SidebarWorkspace
  workspaces: SidebarWorkspace[]
  onSelect?: (id: string) => void
  onCreate?: () => void
  otherServers?: ReactNode
  serversWaiting: boolean
}) {
  const { t } = useTranslation()
  const { t: ts } = useTranslation('sidebar')
  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild>
        <button
          type="button"
          aria-label={t('shell.switchWorkspace', { name: workspace.name })}
          className="flex h-9 w-full cursor-pointer items-center gap-2 rounded-sm px-1.5 text-left transition-colors duration-(--duration-fast) ease-out hover:bg-glass-hover active:bg-glass-active data-[state=open]:bg-glass-hover"
        >
          {workspace.id === 'all' ? (
            <Layers aria-hidden className="text-secondary-text" />
          ) : workspace.icon ? (
            <Avatar
              name={workspace.name}
              icon={workspace.icon}
              size="md"
              shape="square"
              decorative
            />
          ) : (
            <MarkTile />
          )}
          <span className="grid min-w-0 flex-1">
            <span className="truncate font-display text-sm font-semibold tracking-heading">
              {workspace.name}
            </span>
            {workspace.id === 'all' && projectCount != null && (
              <span className="truncate text-xs text-fg-muted">
                {ts('workspaceCount', { count: workspaces.length })} ·{' '}
                {ts('projectCount', { count: projectCount })}
              </span>
            )}
          </span>
          {serversWaiting ? (
            <span
              role="img"
              aria-label={t('shell.serversWaiting')}
              className="size-1.5 shrink-0 rounded-full bg-accent"
            />
          ) : null}
          <ChevronsUpDown aria-hidden className={cn(iconSm, 'text-fg-subtle')} />
        </button>
      </DropdownMenuTrigger>
      <DropdownMenuContent
        align="start"
        className="max-h-(--radix-dropdown-menu-content-available-height) overflow-y-auto"
      >
        <DropdownMenuLabel>{t('shell.workspaces')}</DropdownMenuLabel>
        <DropdownMenuRadioGroup value={workspace.id} onValueChange={(id) => onSelect?.(id)}>
          {unified && (
            <DropdownMenuRadioItem value="all" icon={<Layers aria-hidden />}>
              {ts('allSpaces')} <Kbd>⌥0</Kbd>
            </DropdownMenuRadioItem>
          )}
          {workspaces.map((item, index) => (
            <DropdownMenuRadioItem
              key={item.id}
              value={item.id}
              icon={
                <Avatar
                  name={item.name}
                  icon={item.icon}
                  identity={item.identity}
                  size="xs"
                  shape="square"
                  decorative
                />
              }
            >
              {unified ? ts('solo', { name: item.name }) : item.name}
              {item.waiting && (
                <span
                  role="img"
                  aria-label={ts('waiting')}
                  className="size-1.5 rounded-full bg-accent"
                />
              )}
              {unified && index < 9 && <Kbd>⌥{index + 1}</Kbd>}
            </DropdownMenuRadioItem>
          ))}
        </DropdownMenuRadioGroup>
        {otherServers}
        {onCreate ? (
          <>
            <DropdownMenuSeparator />
            <DropdownMenuItem icon={<Plus aria-hidden />} onSelect={onCreate}>
              {t('shell.newWorkspace')}
            </DropdownMenuItem>
          </>
        ) : null}
      </DropdownMenuContent>
    </DropdownMenu>
  )
}

/**
 * A section of the sidebar: dragged by its header, moved and hidden from its
 * "…". The tools block has no header: other sections move around it, and its
 * entries can hide it. Conversations draws its own header, from the slot.
 */
function SectionBlock({
  id,
  first,
  tools,
  headless = false,
  custom = false,
  title,
  actionLabel,
  onAction,
  workspaceId,
  badge,
  children,
}: {
  id: SectionKey
  first: boolean
  tools?: ReactNode
  headless?: boolean
  custom?: boolean
  title: string
  actionLabel: string
  onAction?: () => void
  workspaceId: string
  /** Shown next to the title while the section is folded. */
  badge?: ReactNode
  children: ReactNode
}) {
  const { t } = useTranslation('sidebar')
  const [collapsed, toggle] = useSectionCollapsed(workspaceId, id)
  const bodyId = `sidebar-section-${id}`
  const arranging = useSidebarArrangement()
  const menu = useRowMenu()
  const sections = arranging?.arrangement.sections
  const sortable = useSortable({
    kind: 'section',
    scope: 'sections',
    id,
    label: t(`sections.${id}`),
    enabled: Boolean(arranging?.canDrag),
    onMove: (key, placement, label) =>
      arranging?.place('section', sections!, key, placement, label),
  })
  const arrangeMenu =
    arranging && sections ? (
      <ArrangeMenu
        open={menu.open}
        onOpenChange={menu.setOpen}
        kind="section"
        list={sections}
        id={id}
        name={t(`sections.${id}`)}
        hideAs="section"
        section
        placement="header"
        touch={false}
      />
    ) : null
  return (
    <div
      className={cn('relative min-w-0', !first && 'mt-4', sortable.indicator)}
      {...sortable.target}
    >
      {custom ? (
        <ArrangeSlot
          value={{
            handle: sortable.handle,
            rowProps: menu.rowProps,
            menu: arrangeMenu,
          }}
        >
          {children}
        </ArrangeSlot>
      ) : (
        <>
          {headless ? null : (
            <div
              {...(arranging ? menu.rowProps : {})}
              {...sortable.handle}
              className="group/row flex h-6.5 items-center justify-between gap-1 pr-1 pl-2 text-xs font-semibold text-fg-subtle"
            >
              <h2 className="flex min-w-0 flex-1">
                <SectionToggle collapsed={collapsed} onToggle={toggle} controls={bodyId}>
                  {title}
                </SectionToggle>
              </h2>
              {collapsed ? badge : null}
              {tools}
              {arrangeMenu}
              {onAction ? (
                <IconButton
                  size="xs"
                  label={actionLabel}
                  icon={<Plus aria-hidden className={iconSm} />}
                  onClick={onAction}
                  className={ghostOnCanvas}
                />
              ) : null}
            </div>
          )}
          {headless ? (
            children
          ) : (
            <div id={bodyId} hidden={collapsed}>
              {children}
            </div>
          )}
        </>
      )}
    </div>
  )
}

/** What waits for review across the projects, on the header of the folded section. */
function ReviewWaiting({ count }: { count: number }) {
  const { t } = useTranslation('projects')
  return <Count value={count} aria-label={t('tabs.reviewWaiting', { count })} />
}

/** A tool entry: a link, dragged among the others, with its "…". */
function NavRow({ item }: { item: SidebarNavItem }) {
  const { t } = useTranslation('sidebar')
  const arranging = useSidebarArrangement()
  const menu = useRowMenu()
  const list = arranging?.arrangement.tools
  const sortable = useSortable({
    kind: 'tool',
    scope: 'tools',
    id: item.id,
    label: item.label,
    enabled: Boolean(arranging?.canDrag),
    onMove: (key, placement, label) => arranging?.place('tool', list!, key, placement, label),
  })
  const trailing = item.count ? (
    <Count value={item.count} tone="accent" aria-label={item.countLabel ?? String(item.count)} />
  ) : (
    item.hint
  )
  return (
    <div
      className={cn('group/row relative min-w-0', sortable.indicator)}
      {...sortable.target}
      {...(arranging ? menu.rowProps : {})}
    >
      <Link
        to={item.href}
        aria-current={item.current ? 'page' : undefined}
        className={cn(rowClasses, arranging && roomForActions)}
        {...sortable.handle}
      >
        {item.icon}
        <span className="min-w-0 flex-1 truncate">{item.label}</span>
        {trailing ? (
          <span
            className={cn(
              'inline-flex',
              arranging && yieldsToActions,
              // A keyboard shortcut means nothing on a touch screen.
              !item.count && '[@media(hover:none)]:hidden',
            )}
          >
            {trailing}
          </span>
        ) : null}
      </Link>
      {arranging && list ? (
        <ArrangeMenu
          open={menu.open}
          onOpenChange={menu.setOpen}
          kind="tool"
          list={list}
          id={item.id}
          name={item.label}
          hideAs="tool"
          sectionOf={{ key: 'tools', name: t('sections.tools') }}
          touch={false}
        />
      ) : null}
    </div>
  )
}

/**
 * The first row of Projects, always there: it is not dragged or hidden with the
 * projects, and the section's header is what moves or hides it.
 */
function AllProjectsRow({
  projectCount,
  href,
  current,
  count,
}: {
  href: string
  current: boolean
  projectCount?: number
  count?: number
}) {
  const { t } = useTranslation('sidebar')
  const { t: tProjects } = useTranslation('projects')
  return (
    <Link to={href} aria-current={current ? 'page' : undefined} className={rowClasses}>
      <FolderTree aria-hidden />
      <span className="min-w-0 flex-1 truncate">{t('allProjects')}</span>
      {projectCount != null ? (
        <Count value={projectCount} />
      ) : count ? (
        <>
          <Count aria-hidden value={count} />
          <span className="sr-only">{tProjects('tabs.reviewWaiting', { count })}</span>
        </>
      ) : null}
    </Link>
  )
}

/** A project: dragged by its row among the other projects, with its "…" in the row. */
function ProjectSlot({
  project,
  ready,
  onSolo,
}: {
  project: SidebarProject
  ready: boolean
  onSolo?: (id: string) => void
}) {
  const { t } = useTranslation('sidebar')
  const arranging = useSidebarArrangement()
  const menu = useRowMenu()
  const list = ready ? arranging?.arrangement.projects : undefined
  const sortable = useSortable({
    kind: 'project',
    scope: 'projects',
    id: project.id,
    label: project.name,
    enabled: ready && Boolean(arranging?.canDrag),
    onMove: (key, placement, label) => arranging?.place('project', list!, key, placement, label),
  })
  const body = project.node ?? <ProjectTree project={project} />
  if (!arranging || !list) return body
  return (
    <div className={cn('relative min-w-0', sortable.indicator)} {...sortable.target}>
      <ArrangeSlot
        value={{
          handle: sortable.handle,
          rowProps: menu.rowProps,
          menu: (
            <ArrangeMenu
              open={menu.open}
              onOpenChange={menu.setOpen}
              kind="project"
              list={list}
              id={project.id}
              name={project.name}
              hideAs="project"
              // An overlay would cover a marker at the row's end.
              placement={project.workspaceId && !project.marker ? 'overlay' : 'inline'}
              // On a touch screen it is always there, beside the button that adds.
              className="[@media(hover:none)]:static [@media(hover:none)]:translate-none"
            >
              {project.workspaceId && onSolo && (
                <DropdownMenuItem onSelect={() => onSolo(project.workspaceId!)}>
                  {t('solo', { name: project.workspaceName })}
                </DropdownMenuItem>
              )}
              {project.workspaceId ? (
                <WorkspaceFavourite project={project} workspaceId={project.workspaceId} />
              ) : (
                <FavouriteMenuItem
                  target={{ kind: 'project', target_id: project.id }}
                  name={project.name}
                />
              )}
            </ArrangeMenu>
          ),
        }}
      >
        {body}
      </ArrangeSlot>
    </div>
  )
}

function WorkspaceFavourite({
  project,
  workspaceId,
}: {
  project: SidebarProject
  workspaceId: string
}) {
  const actions = useFavouriteActions(workspaceId)
  return (
    <FavouritesProvider value={actions}>
      <FavouriteMenuItem target={{ kind: 'project', target_id: project.id }} name={project.name} />
    </FavouritesProvider>
  )
}

function ProjectTree({ project }: { project: SidebarProject }) {
  const slot = useArrangeSlot()
  const hasCurrent = project.items.some((item) => item.current)
  const [expanded, setExpanded] = useState(project.defaultExpanded ?? hasCurrent)
  const Chevron = expanded ? ChevronDown : ChevronRight
  const branchId = `project-${project.id}-items`
  if (project.href && project.items.length === 0) {
    return (
      <div className="group/row relative flex items-center" {...slot?.rowProps}>
        <Link
          {...slot?.handle}
          title={project.workspaceName}
          to={project.href}
          aria-current={project.current ? 'page' : undefined}
          className={cn(rowClasses, 'min-w-0 flex-1 text-fg')}
        >
          <Avatar
            name={project.workspaceName ?? project.name}
            icon={project.icon}
            identity={project.identity}
            size="xs"
            shape="square"
            decorative
          />
          <span className="min-w-0 flex-1 truncate">{project.name}</span>
        </Link>
        {slot?.menu}
        {/* Last, so the row's hover actions never move it out from under the pointer. */}
        {project.marker}
      </div>
    )
  }
  return (
    <>
      <button
        type="button"
        aria-expanded={expanded}
        aria-controls={branchId}
        onClick={() => setExpanded((value) => !value)}
        className={cn(rowClasses, 'w-full cursor-pointer text-left font-semibold text-fg')}
      >
        <Chevron aria-hidden className="-mr-0.75 -ml-0.5 size-3.5" />
        <Avatar
          name={project.name}
          icon={project.icon}
          identity={project.identity}
          size="xs"
          shape="square"
          decorative
        />
        <span className="min-w-0 flex-1 truncate">{project.name}</span>
      </button>
      {expanded ? (
        <div
          id={branchId}
          className="relative ml-4.25 grid gap-px pl-1.75 before:absolute before:inset-y-0.5 before:left-0 before:border-l before:border-glass-divider"
        >
          {project.items.map((item) => {
            const Icon = KIND_ICONS[item.kind]
            return (
              <Link
                key={item.id}
                to={item.href}
                aria-current={item.current ? 'page' : undefined}
                className={rowClasses}
              >
                <Icon aria-hidden />
                <span className="min-w-0 flex-1 truncate">{item.title}</span>
              </Link>
            )
          })}
        </div>
      ) : null}
    </>
  )
}
