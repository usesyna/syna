import {
  ChevronDown,
  ChevronRight,
  ChevronsUpDown,
  FileText,
  FolderTree,
  PanelLeftClose,
  PanelLeftOpen,
  Plug,
  Plus,
  Presentation,
  Search,
  Table2,
} from 'lucide-react'
import { Fragment, useState } from 'react'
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
import { SOURCE_STYLES } from '@/components/ui/sources'
import type { SourceKind } from '@/components/ui/sources'
import {
  ArrangeMenu,
  roomForActions,
  useRowMenu,
  yieldsToActions,
} from '@/features/sidebar/ArrangeMenu'
import { useSidebarArrangement, WithoutArrangement } from '@/features/sidebar/context'
import { FavouriteMenuItem } from '@/features/sidebar/FavouriteControls'
import { useSectionCollapsed } from '@/features/sidebar/collapsed'
import { SECTION_KEYS } from '@/features/sidebar/layout'
import type { SectionKey } from '@/features/sidebar/layout'
import { ArrangeSlot } from '@/features/sidebar/slot'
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
  id: string
  name: string
  identity?: Identity
  items: SidebarProjectItem[]
  defaultExpanded?: boolean
  /** The project home. A project without items is a plain link to it. */
  href?: string
  current?: boolean
  /** Replaces the row and the items above with a rendering of its own, such as a page tree. */
  node?: ReactNode
}

export type SourceSyncState =
  { state: 'synced'; minutesAgo: number } | { state: 'live' } | { state: 'error' }

export interface SidebarSource {
  id: string
  name: string
  kind: SourceKind
  href: string
  sync: SourceSyncState
  current?: boolean
}

export interface SidebarWorkspace {
  id: string
  name: string
  identity?: Identity
}

export interface SidebarUser {
  name: string
  role: string
  identity?: Identity
}

interface SidebarProps {
  workspace: SidebarWorkspace
  workspaces?: SidebarWorkspace[]
  onWorkspaceSelect?: (id: string) => void
  onCreateWorkspace?: () => void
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
  sources: SidebarSource[]
  onAddSource?: () => void
  /** Where to connect the first source, linked while there is none. */
  sourcesHref?: string
  sourcesCurrent?: boolean
  user: SidebarUser
  onOpenSettings?: () => void
  onOpenPeople?: () => void
  onOpenAgents?: () => void
  onOpenAccount?: () => void
  onSignOut?: () => void
  /** Only the Conversations section, with nothing to arrange (a guest's sidebar). */
  conversationsOnly?: boolean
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
  nav,
  conversations,
  favourites,
  allProjects,
  projects,
  onCreateProject,
  projectsLoading = false,
  sources,
  onAddSource,
  sourcesHref,
  sourcesCurrent,
  user,
  onOpenSettings,
  onOpenPeople,
  onOpenAgents,
  onOpenAccount,
  onSignOut,
  conversationsOnly = false,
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
          // Nothing to show and nothing they may connect: no Sources at all.
          (key !== 'sources' || sources.length > 0 || onAddSource),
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

  // Dragging near the top or bottom edge scrolls the list.
  function scrollNearEdges(event: DragEvent<HTMLDivElement>) {
    const box = event.currentTarget.getBoundingClientRect()
    const edge = 40
    if (event.clientY < box.top + edge) event.currentTarget.scrollBy({ top: -14 })
    else if (event.clientY > box.bottom - edge) event.currentTarget.scrollBy({ top: 14 })
  }

  return (
    <div className="flex min-h-0 flex-1 flex-col">
      <div className="grid gap-1.5 px-2 pt-2 pb-1.5">
        <div className="flex items-center gap-1">
          <div className="min-w-0 flex-1">
            <WorkspaceSwitcher
              workspace={workspace}
              workspaces={workspaces ?? [workspace]}
              onSelect={onWorkspaceSelect}
              onCreate={onCreateWorkspace}
            />
          </div>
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
            title={key === 'projects' ? t('shell.projects') : t('shell.sources')}
            actionLabel={key === 'projects' ? t('shell.newProject') : t('shell.addSource')}
            onAction={key === 'projects' ? onCreateProject : onAddSource}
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
                {allProjects ? <AllProjectsRow {...allProjects} /> : null}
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
                  shownProjects.map((project) => <ProjectSlot key={project.id} project={project} />)
                )}
              </div>
            ) : (
              <div className="grid gap-px">
                {sources.map((source) => (
                  <SourceRow key={source.id} source={source} />
                ))}
                {sources.length === 0 && sourcesHref ? (
                  <Link
                    to={sourcesHref}
                    aria-current={sourcesCurrent ? 'page' : undefined}
                    className={rowClasses}
                  >
                    <Plug aria-hidden />
                    <span className="min-w-0 flex-1 truncate">{t('shell.connectSource')}</span>
                  </Link>
                ) : null}
              </div>
            )}
          </SectionBlock>
        ))}
        {conversationsOnly || arranging?.status === 'pending' ? null : more}
      </div>

      <UserMenu
        user={user}
        onOpenSettings={onOpenSettings}
        onOpenPeople={onOpenPeople}
        onOpenAgents={onOpenAgents}
        onOpenAccount={onOpenAccount}
        onSignOut={onSignOut}
      />
    </div>
  )
}

function WorkspaceSwitcher({
  workspace,
  workspaces,
  onSelect,
  onCreate,
}: {
  workspace: SidebarWorkspace
  workspaces: SidebarWorkspace[]
  onSelect?: (id: string) => void
  onCreate?: () => void
}) {
  const { t } = useTranslation()
  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild>
        <button
          type="button"
          aria-label={t('shell.switchWorkspace', { name: workspace.name })}
          className="flex h-9 w-full cursor-pointer items-center gap-2 rounded-sm px-1.5 text-left transition-colors duration-(--duration-fast) ease-out hover:bg-glass-hover active:bg-glass-active data-[state=open]:bg-glass-hover"
        >
          <MarkTile />
          <span className="min-w-0 flex-1 truncate font-display text-[0.9375rem] font-semibold tracking-heading">
            {workspace.name}
          </span>
          <ChevronsUpDown aria-hidden className={cn(iconSm, 'text-fg-subtle')} />
        </button>
      </DropdownMenuTrigger>
      <DropdownMenuContent align="start">
        <DropdownMenuLabel>{t('shell.workspaces')}</DropdownMenuLabel>
        <DropdownMenuRadioGroup value={workspace.id} onValueChange={(id) => onSelect?.(id)}>
          {workspaces.map((item) => (
            <DropdownMenuRadioItem
              key={item.id}
              value={item.id}
              icon={
                <Avatar
                  name={item.name}
                  identity={item.identity}
                  size="xs"
                  shape="square"
                  decorative
                />
              }
            >
              {item.name}
            </DropdownMenuRadioItem>
          ))}
        </DropdownMenuRadioGroup>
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
  href,
  current,
  count,
}: {
  href: string
  current: boolean
  count?: number
}) {
  const { t } = useTranslation('sidebar')
  const { t: tProjects } = useTranslation('projects')
  return (
    <Link to={href} aria-current={current ? 'page' : undefined} className={rowClasses}>
      <FolderTree aria-hidden />
      <span className="min-w-0 flex-1 truncate">{t('allProjects')}</span>
      {count ? (
        <>
          <Count aria-hidden value={count} />
          <span className="sr-only">{tProjects('tabs.reviewWaiting', { count })}</span>
        </>
      ) : null}
    </Link>
  )
}

/** A project: dragged by its row among the other projects, with its "…" in the row. */
function ProjectSlot({ project }: { project: SidebarProject }) {
  const arranging = useSidebarArrangement()
  const menu = useRowMenu()
  const list = arranging?.arrangement.projects
  const sortable = useSortable({
    kind: 'project',
    scope: 'projects',
    id: project.id,
    label: project.name,
    enabled: Boolean(arranging?.canDrag),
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
              placement="inline"
            >
              <FavouriteMenuItem
                target={{ kind: 'project', target_id: project.id }}
                name={project.name}
              />
            </ArrangeMenu>
          ),
        }}
      >
        {body}
      </ArrangeSlot>
    </div>
  )
}

function ProjectTree({ project }: { project: SidebarProject }) {
  const hasCurrent = project.items.some((item) => item.current)
  const [expanded, setExpanded] = useState(project.defaultExpanded ?? hasCurrent)
  const Chevron = expanded ? ChevronDown : ChevronRight
  const branchId = `project-${project.id}-items`
  if (project.href && project.items.length === 0) {
    return (
      <Link
        to={project.href}
        aria-current={project.current ? 'page' : undefined}
        className={cn(rowClasses, 'text-fg')}
      >
        <Avatar
          name={project.name}
          identity={project.identity}
          size="xs"
          shape="square"
          decorative
        />
        <span className="min-w-0 flex-1 truncate">{project.name}</span>
      </Link>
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

function SourceRow({ source }: { source: SidebarSource }) {
  const { t } = useTranslation()
  const { icon: Icon, vars } = SOURCE_STYLES[source.kind]
  const { sync } = source
  const label =
    sync.state === 'synced'
      ? t('shell.syncedAgo', { count: sync.minutesAgo })
      : sync.state === 'live'
        ? t('shell.live')
        : t('shell.syncFailed')
  return (
    <Link
      to={source.href}
      aria-current={source.current ? 'page' : undefined}
      className={cn(rowClasses, vars)}
    >
      <Icon aria-hidden className="text-(--source)" />
      <span className="min-w-0 flex-1 truncate">{source.name}</span>
      <span
        className={cn(
          'inline-flex items-center gap-1.5 text-xs tabular-nums',
          sync.state === 'synced' && 'font-regular text-fg-subtle',
          sync.state === 'live' && 'font-medium text-fg-muted',
          sync.state === 'error' && 'font-medium text-danger-text',
        )}
      >
        <i
          aria-hidden
          className={cn(
            'size-1.5 rounded-full',
            sync.state === 'synced' && 'bg-success',
            sync.state === 'live' && 'bg-accent',
            sync.state === 'error' && 'bg-danger',
          )}
        />
        {label}
      </span>
    </Link>
  )
}
