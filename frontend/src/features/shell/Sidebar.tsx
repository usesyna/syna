import {
  ChevronDown,
  ChevronRight,
  ChevronsUpDown,
  FileText,
  LogOut,
  Moon,
  PanelLeftClose,
  PanelLeftOpen,
  Plug,
  Plus,
  Presentation,
  Search,
  Settings,
  Sun,
  Table2,
  UserRound,
} from 'lucide-react'
import { Fragment, useState } from 'react'
import type { ReactNode } from 'react'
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
import { SUPPORTED_LANGUAGES } from '@/i18n'
import { cn } from '@/lib/cn'
import { useTheme } from '@/lib/theme'
import type { ThemePreference, TransparencyPreference } from '@/lib/theme'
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
  projects: SidebarProject[]
  onCreateProject?: () => void
  /** Shows placeholder rows while the projects load. */
  projectsLoading?: boolean
  sources: SidebarSource[]
  onAddSource?: () => void
  /** Where to connect the first source, linked while there is none. */
  sourcesHref?: string
  sourcesCurrent?: boolean
  /** A guest: only the conversations, no projects or sources. */
  conversationsOnly?: boolean
  user: SidebarUser
  onOpenSettings?: () => void
  onOpenAccount?: () => void
  onSignOut?: () => void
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
  projects,
  onCreateProject,
  projectsLoading = false,
  sources,
  onAddSource,
  sourcesHref,
  sourcesCurrent,
  conversationsOnly = false,
  user,
  onOpenSettings,
  onOpenAccount,
  onSignOut,
}: SidebarProps) {
  const { t } = useTranslation()
  const { openCommandPalette, canCollapseSidebar, sidebarCollapsed, setSidebarCollapsed } =
    useShell()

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

      <div className="min-h-0 flex-1 overflow-y-auto px-2 pt-1 pb-3">
        <nav aria-label={t('shell.nav')} className="grid gap-px">
          {nav.map((item) => (
            <Link
              key={item.id}
              to={item.href}
              aria-current={item.current ? 'page' : undefined}
              className={rowClasses}
            >
              {item.icon}
              <span className="min-w-0 flex-1 truncate">{item.label}</span>
              {item.count ? (
                <Count
                  value={item.count}
                  tone="accent"
                  aria-label={item.countLabel ?? String(item.count)}
                />
              ) : (
                item.hint
              )}
            </Link>
          ))}
        </nav>

        {conversations}

        {conversationsOnly ? null : (
          <>
            <SectionHead
              title={t('shell.projects')}
              actionLabel={t('shell.newProject')}
              onAction={onCreateProject}
            />
            <div className="grid gap-px">
              {projectsLoading ? (
                <div aria-busy className="grid gap-3 px-2 py-2">
                  <span className="sr-only">{t('ui.loading')}</span>
                  <Skeleton className="w-3/4" />
                  <Skeleton className="w-1/2" />
                </div>
              ) : (
                projects.map((project) =>
                  project.node ? (
                    <Fragment key={project.id}>{project.node}</Fragment>
                  ) : (
                    <ProjectTree key={project.id} project={project} />
                  ),
                )
              )}
            </div>

            <SectionHead
              title={t('shell.sources')}
              actionLabel={t('shell.addSource')}
              onAction={onAddSource}
            />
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
          </>
        )}
      </div>

      <UserFooter
        user={user}
        onOpenSettings={onOpenSettings}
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

function SectionHead({
  title,
  actionLabel,
  onAction,
}: {
  title: string
  actionLabel: string
  onAction?: () => void
}) {
  return (
    <div className="mt-4 flex h-6.5 items-center justify-between pr-1 pl-2 text-xs font-semibold text-fg-subtle">
      <h2>{title}</h2>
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

function UserFooter({
  user,
  onOpenSettings,
  onOpenAccount,
  onSignOut,
}: {
  user: SidebarUser
  onOpenSettings?: () => void
  onOpenAccount?: () => void
  onSignOut?: () => void
}) {
  const { t, i18n } = useTranslation()
  const { theme, resolvedTheme, setTheme, transparency, setTransparency } = useTheme()
  const next = resolvedTheme === 'dark' ? 'light' : 'dark'
  return (
    <div className="flex shrink-0 items-center gap-1 border-t border-glass-divider p-2 text-sm">
      <div className="flex h-9 min-w-0 flex-1 items-center gap-2 px-1.5">
        <Avatar name={user.name} identity={user.identity} decorative />
        <div className="min-w-0 flex-1 leading-tight">
          <b className="block truncate font-semibold">{user.name}</b>
          <span className="block truncate text-xs text-fg-subtle">{user.role}</span>
        </div>
      </div>
      <IconButton
        label={next === 'dark' ? t('shell.switchToDark') : t('shell.switchToLight')}
        icon={next === 'dark' ? <Moon aria-hidden /> : <Sun aria-hidden />}
        onClick={() => setTheme(next)}
        className={ghostOnCanvas}
      />
      <DropdownMenu>
        <DropdownMenuTrigger asChild>
          <IconButton
            label={t('shell.preferences')}
            icon={<Settings aria-hidden />}
            className={ghostOnCanvas}
          />
        </DropdownMenuTrigger>
        <DropdownMenuContent side="top" align="end">
          <DropdownMenuLabel>{t('theme.label')}</DropdownMenuLabel>
          <DropdownMenuRadioGroup
            value={theme}
            onValueChange={(value) => setTheme(value as ThemePreference)}
          >
            {(['light', 'dark', 'system'] as const).map((option) => (
              <DropdownMenuRadioItem key={option} value={option}>
                {t(`theme.${option}`)}
              </DropdownMenuRadioItem>
            ))}
          </DropdownMenuRadioGroup>
          <DropdownMenuSeparator />
          <DropdownMenuLabel>{t('transparency.label')}</DropdownMenuLabel>
          <DropdownMenuRadioGroup
            value={transparency}
            onValueChange={(value) => setTransparency(value as TransparencyPreference)}
          >
            {(['system', 'reduced'] as const).map((option) => (
              <DropdownMenuRadioItem key={option} value={option}>
                {t(`transparency.${option}`)}
              </DropdownMenuRadioItem>
            ))}
          </DropdownMenuRadioGroup>
          <DropdownMenuSeparator />
          <DropdownMenuLabel>{t('language.label')}</DropdownMenuLabel>
          <DropdownMenuRadioGroup
            value={i18n.resolvedLanguage ?? 'en'}
            onValueChange={(value) => void i18n.changeLanguage(value)}
          >
            {SUPPORTED_LANGUAGES.map((language) => (
              <DropdownMenuRadioItem key={language} value={language} lang={language}>
                {t(`language.${language}`)}
              </DropdownMenuRadioItem>
            ))}
          </DropdownMenuRadioGroup>
          {onOpenSettings || onOpenAccount || onSignOut ? <DropdownMenuSeparator /> : null}
          {onOpenAccount ? (
            <DropdownMenuItem icon={<UserRound aria-hidden />} onSelect={onOpenAccount}>
              {t('shell.account')}
            </DropdownMenuItem>
          ) : null}
          {onOpenSettings ? (
            <DropdownMenuItem icon={<Settings aria-hidden />} onSelect={onOpenSettings}>
              {t('shell.settings')}
            </DropdownMenuItem>
          ) : null}
          {onSignOut ? (
            <DropdownMenuItem icon={<LogOut aria-hidden />} onSelect={onSignOut}>
              {t('shell.signOut')}
            </DropdownMenuItem>
          ) : null}
        </DropdownMenuContent>
      </DropdownMenu>
    </div>
  )
}
