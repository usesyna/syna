import { ChevronLeft, ChevronRight, ChevronsUpDown, Lock, ServerCog, Trash2 } from 'lucide-react'
import { useEffect, useId, useRef, useState } from 'react'
import type { KeyboardEvent, ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useLocation, useNavigate } from 'react-router'
import { isAdminRole, useMe, useProjects, useWorkspaces } from '@/api/hooks'
import type { Project, Workspace } from '@/api/hooks'
import { Avatar } from '@/components/ui/Avatar'
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from '@/components/ui/DropdownMenu'
import { SearchField } from '@/components/ui/Input'
import { rowClasses } from '@/features/shell/Sidebar'
import { useWorkspaceLabel } from '@/features/shell/workspaceLabel'
import { useAgents } from '@/features/workspaceAgents/api'
import { cn } from '@/lib/cn'
import { useLinkingOn } from '@/features/linked/api'
import { paths, settingsPaths } from '@/lib/paths'
import type { AdminSection, SettingsSection, YouSection } from '@/lib/paths'
import { usePageName } from '../lines/names'
import { pageClosed, SERVER_PAGES, workspacePages, YOU_PAGES } from '../lines/registry'
import type { PageId } from '../lines/registry'
import { useWorkspaceMembers } from './frame'
import { PageIcon } from './icons'
import { returnAddress, setSettingsQuery, useSettingsQuery, useSettingsSearchFocus } from './memory'
import { placeWorkspace, settingsPlace } from './registry'
import { useSettingsSearch } from './search'
import type { SettingsSearch } from './search'
import { PageSummary, useNeedsLook } from './PageSummary'

/** Moves the focus through the rows of the index with the arrow keys. */
function arrowKeys(event: KeyboardEvent<HTMLElement>) {
  if (event.key !== 'ArrowDown' && event.key !== 'ArrowUp') return
  const rows = Array.from(
    event.currentTarget.querySelectorAll<HTMLElement>('a[href], button:not([disabled])'),
  )
  const at = rows.indexOf(document.activeElement as HTMLElement)
  if (at < 0) return
  const next =
    rows[event.key === 'ArrowDown' ? Math.min(rows.length - 1, at + 1) : Math.max(0, at - 1)]
  if (next) {
    event.preventDefault()
    next.focus()
  }
}

/** Where Settings returns to, and its name. */
export function useBack(appWorkspace: Workspace) {
  const label = useWorkspaceLabel()
  const projects = useProjects(appWorkspace.id).data
  const to = returnAddress() ?? paths.workspace(appWorkspace.slug)
  const inProject = /^\/w\/([^/]+)\/p\/([^/?#]+)/.exec(to)
  const project =
    inProject && inProject[1] === appWorkspace.slug
      ? projects?.find((item) => item.slug === inProject[2])
      : undefined
  return { to, name: project?.name ?? label(appWorkspace) }
}

/** The workspace and the project the address is about, else the workspace in use. */
export function useOnScreen(appWorkspace: Workspace): { workspace: Workspace; project?: Project } {
  const { pathname } = useLocation()
  const place = settingsPlace(pathname)
  const workspaces = useWorkspaces()
  const slug = placeWorkspace(place)
  const workspace = workspaces.find((item) => item.slug === slug) ?? appWorkspace
  const projectSlug = place?.scope === 'page' ? place.project : undefined
  const projects = useProjects(projectSlug ? workspace.id : undefined).data
  return { workspace, project: projects?.find((item) => item.slug === projectSlug) }
}

/** The field of the search. `/` and ⌘, put the cursor here. */
export function SettingsSearchField({ className }: { className?: string }) {
  const { t } = useTranslation('settings')
  const query = useSettingsQuery()
  const asked = useSettingsSearchFocus()
  const seen = useRef(asked)
  const box = useRef<HTMLDivElement>(null)
  useEffect(() => {
    if (seen.current === asked) return
    seen.current = asked
    const input = box.current?.querySelector('input')
    input?.focus()
    input?.select()
  }, [asked])
  return (
    <div ref={box} role="search" className={className}>
      <SearchField
        label={t('find.field')}
        placeholder={t('find.field')}
        shortcut="/"
        value={query}
        onValueChange={setSettingsQuery}
      />
    </div>
  )
}

/** The index of Settings, in place of the sidebar: You, the workspace on screen, the server. */
export function SettingsSidebar({ appWorkspace }: { appWorkspace: Workspace }) {
  const { t } = useTranslation('settings')
  const back = useBack(appWorkspace)
  const { workspace, project } = useOnScreen(appWorkspace)
  const search = useSettingsSearch(workspace, project)
  return (
    <div className="flex min-h-0 flex-1 flex-col">
      <div className="grid gap-1 px-2 pt-2 pb-1.5">
        <Link
          to={back.to}
          className="flex h-8 min-w-0 items-center gap-1.5 rounded-sm px-1.5 text-sm font-medium text-fg-muted transition-colors duration-(--duration-fast) ease-out hover:bg-glass-hover hover:text-fg"
        >
          <ChevronLeft aria-hidden className="shrink-0" />
          <span className="truncate">{t('shell.back', { name: back.name })}</span>
        </Link>
        <h2 className="px-2 pt-1 font-display text-xl font-semibold tracking-heading">
          {t('shell.title')}
        </h2>
        <SettingsSearchField className="mt-1" />
      </div>
      <nav
        aria-label={t('shell.index')}
        onKeyDown={arrowKeys}
        className="min-h-0 flex-1 overflow-x-hidden overflow-y-auto px-2 pt-1 pb-3"
      >
        <IndexGroups workspace={workspace} search={search} />
      </nav>
    </div>
  )
}

function IndexGroups({
  workspace,
  search,
  phone = false,
}: {
  workspace: Workspace
  search?: SettingsSearch
  phone?: boolean
}) {
  const { t } = useTranslation('settings')
  const me = useMe().data!.user
  const { pathname } = useLocation()
  const place = settingsPlace(pathname)
  const linking = useLinkingOn()
  const current = place?.scope === 'page' && !phone ? place.page : null
  const row = (page: PageId, to: string, locked = false) => (
    <Entry
      key={page}
      page={page}
      to={to}
      current={current === page}
      locked={locked}
      faded={Boolean(search?.query) && !search!.found.has(page)}
      phone={phone}
      workspace={workspace}
    />
  )
  const gap = phone ? 'mt-7' : 'mt-4'
  return (
    <>
      <div className={phone ? 'mt-5' : 'mt-2'}>
        <Head
          icon={<Avatar name={me.name} photo={me.avatar_url ?? null} size="xs" decorative />}
          name={t('shell.groups.you')}
          note={t('menu.youOnly')}
        />
        <div className={rows(phone)}>
          {YOU_PAGES.filter((page) => page !== 'servers' || linking).map((page) =>
            row(`you.${page}`, settingsPaths.you(page as YouSection)),
          )}
        </div>
      </div>
      <div className={gap}>
        <SpaceSwitcher workspace={workspace} />
        <div className={rows(phone)}>
          {workspacePages(workspace).map((page) =>
            row(
              `ws.${page}`,
              settingsPaths.workspace(workspace.slug, page as SettingsSection),
              pageClosed(workspace, page),
            ),
          )}
          <ProjectEntries
            key={workspace.id}
            workspace={workspace}
            current={place?.scope === 'page' ? place.project : undefined}
            query={search?.query ?? ''}
            phone={phone}
          />
        </div>
      </div>
      {me.is_instance_admin ? (
        <div className={gap}>
          <Head
            icon={<ServerCog aria-hidden className="size-4" />}
            name={t('menu.administration')}
            note={t('menu.wholeServer')}
          />
          <div className={rows(phone)}>
            {SERVER_PAGES.map((page) =>
              row(`server.${page}`, settingsPaths.server(page as AdminSection)),
            )}
          </div>
        </div>
      ) : null}
    </>
  )
}

function rows(phone: boolean) {
  return phone ? 'border-t border-border' : 'grid grid-cols-1 gap-px'
}

function Head({ icon, name, note }: { icon: ReactNode; name: string; note: string }) {
  return (
    <div className="flex h-(--row-height) items-center gap-2 px-2 text-sm">
      <span className="grid size-5 shrink-0 place-items-center text-fg-muted">{icon}</span>
      <h3 className="min-w-0 flex-1 truncate font-semibold text-fg">{name}</h3>
      <span className="shrink-0 text-xs text-fg-muted">{note}</span>
    </div>
  )
}

function Entry({
  page,
  to,
  current,
  locked,
  faded,
  phone,
  workspace,
}: {
  page: PageId
  to: string
  current: boolean
  locked: boolean
  faded: boolean
  phone: boolean
  workspace: Workspace
}) {
  const { t } = useTranslation('settings')
  const name = usePageName()
  const look = useNeedsLook(page)
  const absent = useAbsent(page, workspace)
  const mark = locked ? (
    <Lock role="img" aria-label={t('menu.lock')} className="size-3.5 shrink-0 text-fg-subtle" />
  ) : look ? (
    <span
      role="img"
      aria-label={t('menu.look')}
      className="size-1.75 shrink-0 rounded-full bg-accent"
    />
  ) : null
  if (absent) return null
  if (phone) {
    return (
      <Link
        to={to}
        className="flex min-h-14.5 items-center gap-3 border-b border-border px-2 py-2 outline-none focus-visible:shadow-focus"
      >
        <PageIcon page={page} className="size-4.5 shrink-0 text-fg-muted" />
        <span className="grid min-w-0 flex-1 leading-snug">
          <span className="truncate text-lg font-medium">{name(page)}</span>
          <PageSummary page={page} workspace={workspace} closed={locked} />
        </span>
        {mark}
        <ChevronRight aria-hidden className="size-4 shrink-0 text-fg-subtle" />
      </Link>
    )
  }
  return (
    <Link
      to={to}
      aria-current={current ? 'page' : undefined}
      onClick={() => setSettingsQuery('')}
      className={cn(
        rowClasses,
        'transition-[background-color,color,opacity]',
        faded && 'opacity-45',
      )}
    >
      <PageIcon page={page} className="size-4 shrink-0" />
      <span className="min-w-0 flex-1 truncate">{name(page)}</span>
      {mark}
    </Link>
  )
}

/** A page with nothing on it for this person: no agents, for who cannot make one. */
function useAbsent(page: PageId, workspace: Workspace): boolean {
  const asked = page === 'ws.agents' && !isAdminRole(workspace.role)
  const { data } = useAgents(workspace.id, asked)
  return asked && !data?.agents.length
}

/** The projects of the workspace, folded in one row that opens by itself inside a project. */
function ProjectEntries({
  workspace,
  current,
  query,
  phone,
}: {
  workspace: Workspace
  /** The slug of the project on screen. */
  current?: string
  query: string
  phone: boolean
}) {
  const { t } = useTranslation('settings')
  const projects = useProjects(workspace.id).data
  const list = useId()
  const [open, setOpen] = useState(Boolean(current))
  const [shown, setShown] = useState(current)
  if (shown !== current) {
    setShown(current)
    if (current) setOpen(true)
  }
  if (!projects?.length) return null
  const words = query.trim().toLocaleLowerCase()
  const faded = (name: string) => Boolean(words) && !name.toLocaleLowerCase().includes(words)
  return (
    <>
      <button
        type="button"
        aria-expanded={open}
        aria-controls={open ? list : undefined}
        onClick={() => setOpen(!open)}
        className={cn(
          'w-full cursor-pointer text-left outline-none focus-visible:shadow-focus',
          phone
            ? 'flex min-h-14.5 items-center gap-3 border-b border-border px-2 py-2'
            : cn(rowClasses, 'transition-[background-color,color,opacity]'),
          !phone && projects.every((project) => faded(project.name)) && 'opacity-45',
        )}
      >
        <PageIcon
          page="project.project"
          className={phone ? 'size-4.5 shrink-0 text-fg-muted' : 'size-4 shrink-0'}
        />
        <span className={cn('min-w-0 flex-1 truncate', phone && 'text-lg font-medium')}>
          {t('find.projects')}
        </span>
        <span className="shrink-0 text-xs text-fg-muted tabular-nums">{projects.length}</span>
        <ChevronRight
          aria-hidden
          className={cn(
            'shrink-0 text-fg-subtle transition-transform duration-(--duration-fast) motion-reduce:transition-none',
            phone ? 'size-4' : 'size-3.5',
            open && 'rotate-90',
          )}
        />
      </button>
      {open ? (
        <ul id={list} aria-label={t('find.projects')} className={phone ? undefined : 'grid gap-px'}>
          {projects.map((project) => (
            <li key={project.id} className="min-w-0">
              <Link
                to={settingsPaths.project(workspace.slug, project.slug)}
                aria-current={project.slug === current ? 'page' : undefined}
                onClick={() => setSettingsQuery('')}
                className={
                  phone
                    ? 'flex min-h-12 items-center gap-3 border-b border-border py-2 pr-2 pl-9.5 outline-none focus-visible:shadow-focus'
                    : cn(
                        rowClasses,
                        'pl-6 transition-[background-color,color,opacity]',
                        faded(project.name) && 'opacity-45',
                      )
                }
              >
                <Avatar
                  name={project.name}
                  icon={project.icon}
                  size="xs"
                  shape="square"
                  decorative
                />
                <span className="min-w-0 flex-1 truncate">{project.name}</span>
                {phone ? (
                  <ChevronRight aria-hidden className="size-4 shrink-0 text-fg-subtle" />
                ) : null}
              </Link>
            </li>
          ))}
        </ul>
      ) : null}
    </>
  )
}

/** What the person is in a workspace and how many people it has. */
function SpaceNote({ workspace }: { workspace: Workspace }) {
  const { t } = useTranslation('settings')
  const count = useWorkspaceMembers(workspace).data?.filter((m) => m.status === 'active').length
  if (workspace.kind === 'personal') return <>{t('menu.only')}</>
  if (workspace.role === 'guest') return <>{t('menu.guest')}</>
  return <>{count ? t(`menu.${workspace.role}`, { count }) : t(`menu.${workspace.role}Plain`)}</>
}

/** The name of the workspace on screen, which changes workspace and keeps the page. */
function SpaceSwitcher({ workspace }: { workspace: Workspace }) {
  const { t } = useTranslation('settings')
  const label = useWorkspaceLabel()
  const navigate = useNavigate()
  const { pathname } = useLocation()
  const place = settingsPlace(pathname)
  const workspaces = useWorkspaces()
  const go = (to: Workspace) => {
    setSettingsQuery('')
    const page = place?.scope === 'page' && place.page.startsWith('ws.') ? place.page.slice(3) : ''
    const kept = workspacePages(to).find((item) => item === page)
    if (place?.scope === 'root' || place?.scope === 'spaces') {
      void navigate(`${settingsPaths.root}?w=${encodeURIComponent(to.slug)}`, { replace: true })
    } else void navigate(settingsPaths.workspace(to.slug, kept))
  }
  return (
    <DropdownMenu defaultOpen={place?.scope === 'spaces'}>
      <DropdownMenuTrigger asChild>
        <button
          type="button"
          title={t('menu.switch')}
          className="flex h-(--row-height) w-full cursor-pointer items-center gap-2 rounded-sm px-2 text-left text-sm outline-none hover:bg-glass-hover focus-visible:shadow-focus data-[state=open]:bg-glass-active"
        >
          <Avatar
            name={label(workspace)}
            icon={workspace.icon}
            size="xs"
            shape="square"
            decorative
          />
          <span className="min-w-0 flex-1 truncate font-semibold text-fg">{label(workspace)}</span>
          <ChevronsUpDown aria-hidden className="size-3.5 shrink-0 text-fg-subtle" />
          <span className="sr-only">{t('menu.switch')}</span>
        </button>
      </DropdownMenuTrigger>
      <DropdownMenuContent align="start" className="max-h-[70vh] w-72 overflow-y-auto">
        <DropdownMenuLabel>{t('menu.which')}</DropdownMenuLabel>
        {workspaces.map((item) => (
          <DropdownMenuItem
            key={item.id}
            onSelect={() => go(item)}
            className="h-auto py-1.5"
            icon={
              <Avatar name={label(item)} icon={item.icon} size="sm" shape="square" decorative />
            }
          >
            <span className="grid min-w-0 flex-1 leading-snug">
              <span className={cn('truncate', item.id === workspace.id && 'font-semibold')}>
                {label(item)}
              </span>
              <span className="truncate text-xs text-fg-muted">
                <SpaceNote workspace={item} />
              </span>
            </span>
          </DropdownMenuItem>
        ))}
        <DropdownMenuSeparator />
        <DropdownMenuItem
          onSelect={() => void navigate(settingsPaths.trash)}
          className="h-auto py-1.5"
          icon={<Trash2 aria-hidden />}
        >
          <span className="grid min-w-0 flex-1 leading-snug">
            <span>{t('menu.deleted')}</span>
            <span className="truncate text-xs text-fg-muted">{t('menu.deletedHint')}</span>
          </span>
        </DropdownMenuItem>
      </DropdownMenuContent>
    </DropdownMenu>
  )
}

/** The index as a page of its own, on a phone: each entry says how things are now. */
export function SettingsHome({
  appWorkspace,
  workspace,
  results,
}: {
  appWorkspace: Workspace
  /** The one on screen. */
  workspace: Workspace
  /** What the search found, in place of the index. */
  results?: ReactNode
}) {
  const { t } = useTranslation('settings')
  const back = useBack(appWorkspace)
  return (
    <div className={results ? undefined : 'mx-auto w-full max-w-200 px-4 pt-3 pb-16'}>
      {results ? null : (
        <>
          <Link
            to={back.to}
            className="mb-3 inline-flex h-8 max-w-full items-center gap-1 rounded-sm pr-2 text-sm font-medium text-fg-muted hover:text-fg"
          >
            <ChevronLeft aria-hidden className="shrink-0" />
            <span className="truncate">{t('shell.back', { name: back.name })}</span>
          </Link>
          <h1 className="font-display text-3xl leading-tight font-bold tracking-display">
            {t('shell.title')}
          </h1>
        </>
      )}
      {/* The same field before and while searching: the cursor stays in it. */}
      <SettingsSearchField className={results ? 'px-5 pt-6 sm:px-10' : 'mt-4'} />
      {results ?? (
        <nav aria-label={t('shell.index')}>
          <IndexGroups workspace={workspace} phone />
        </nav>
      )}
    </div>
  )
}
