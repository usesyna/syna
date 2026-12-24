import { ChevronLeft, ChevronRight, Eye, Search, ServerCog, Trash2, Users } from 'lucide-react'
import { useState } from 'react'
import type { KeyboardEvent, ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useLocation } from 'react-router'
import { useMe, useProjects, useWorkspaces } from '@/api/hooks'
import type { Project, Workspace } from '@/api/hooks'
import { Avatar } from '@/components/ui/Avatar'
import { Switch } from '@/components/ui/Checkbox'
import { iconSm } from '@/components/ui/icon'
import { SearchField } from '@/components/ui/Input'
import { Kbd, modKeyLabel } from '@/components/ui/Kbd'
import { rowClasses } from '@/features/shell/Sidebar'
import { useWorkspaceLabel } from '@/features/shell/workspaceLabel'
import { cn } from '@/lib/cn'
import { paths, settingsPaths } from '@/lib/paths'
import type { WorkspaceSection } from '@/lib/paths'
import { ReadOnlyBadge } from './frame'
import { SectionIcon } from './icons'
import { recentProjects, recentWorkspaces, returnAddress, setSettingsSearchOpen } from './memory'
import {
  normalise,
  placeWorkspace,
  projectAccess,
  SERVER_SECTIONS,
  settingsPlace,
  showsProjects,
  workspaceAccess,
  workspaceSections,
  YOU_SECTIONS,
} from './registry'
import type { SettingsPlace } from './registry'

/** Workspaces listed by themselves up to this many; beyond, the recent ones and "All workspaces". */
export const RECENT_WORKSPACES = 4
/** Projects listed under a workspace before "All projects". */
export const RECENT_PROJECTS = 3

/** The workspaces shown first: those used last, else the one in use, never more than a few. */
export function recentFirst(
  workspaces: Workspace[],
  recent: string[],
  fallback: Workspace | undefined,
): Workspace[] {
  const picked = recent
    .map((slug) => workspaces.find((workspace) => workspace.slug === slug))
    .filter((workspace): workspace is Workspace => Boolean(workspace))
  const list = picked.length ? picked : fallback ? [fallback] : []
  return list.slice(0, RECENT_WORKSPACES)
}

/** The projects of a workspace split for Settings: the ones the person changes, the others. */
export function projectLists(projects: Project[], filter: string, language: string) {
  const words = normalise(filter).trim()
  const sorted = [...projects].sort((a, b) => a.name.localeCompare(b.name, language))
  const matching = sorted.filter((project) => !words || normalise(project.name).includes(words))
  const editable = (project: Project) => projectAccess(project) === 'edit'
  return {
    all: sorted,
    editable: matching.filter(editable),
    readOnly: matching.filter((project) => !editable(project)),
    readOnlyTotal: sorted.filter((project) => !editable(project)).length,
  }
}

/** The projects shown under a workspace before "All projects": the ones used last, else the first. */
export function recentProjectsOf(projects: Project[], recent: string[]) {
  const used = recent
    .map((slug) => projects.find((project) => project.slug === slug))
    .filter((project): project is Project => Boolean(project))
  if (used.length) return used.slice(0, RECENT_PROJECTS)
  return projectLists(projects, '', 'en').editable.slice(0, RECENT_PROJECTS)
}

function useRole() {
  const { t } = useTranslation()
  return (workspace: Workspace) => t(`roles.${workspace.role}`)
}

/** Moves the focus through the rows of the index with the arrow keys. */
function arrowKeys(event: KeyboardEvent<HTMLElement>) {
  if (event.key !== 'ArrowDown' && event.key !== 'ArrowUp') return
  const rows = Array.from(
    event.currentTarget.querySelectorAll<HTMLElement>('a[href], button:not([disabled]), input'),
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

function GroupHead({ icon, name, scope }: { icon: ReactNode; name: string; scope: string }) {
  return (
    <div className="px-2 pb-1">
      <h3 className="flex items-center gap-1.5 text-xs font-bold text-fg">
        {icon}
        {name}
      </h3>
      <p className="text-xs text-fg-subtle">{scope}</p>
    </div>
  )
}

function Sub({ children, className }: { children: ReactNode; className?: string }) {
  return (
    <div
      className={cn('px-2 pt-1.5 pb-0.5 text-[0.6875rem] font-semibold text-fg-subtle', className)}
    >
      {children}
    </div>
  )
}

function ReadOnlyMark() {
  const { t } = useTranslation('settings')
  return (
    <Eye
      role="img"
      aria-label={t('shell.readOnly')}
      className={cn(iconSm, 'ml-auto shrink-0 text-fg-subtle')}
    />
  )
}

function Row({
  to,
  current,
  icon,
  children,
  locked,
  showReadOnly,
  className,
}: {
  to: string
  current: boolean
  icon: ReactNode
  children: ReactNode
  locked?: boolean
  showReadOnly?: boolean
  className?: string
}) {
  return (
    <Link to={to} aria-current={current ? 'page' : undefined} className={cn(rowClasses, className)}>
      {icon}
      <span className="min-w-0 flex-1 truncate">{children}</span>
      {showReadOnly ? <ReadOnlyBadge /> : locked ? <ReadOnlyMark /> : null}
    </Link>
  )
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

/**
 * The index of Settings in place of the sidebar, grouped by who a setting applies to: You, the
 * workspaces (one open at a time, with its projects), the server for its admins.
 */
export function SettingsSidebar({ appWorkspace }: { appWorkspace: Workspace }) {
  const { t } = useTranslation('settings')
  const { pathname } = useLocation()
  const place = settingsPlace(pathname)
  const back = useBack(appWorkspace)
  return (
    <div className="flex min-h-0 flex-1 flex-col">
      <div className="grid gap-1 px-2 pt-2 pb-1.5">
        <Link
          to={back.to}
          className="flex h-8 min-w-0 items-center gap-1.5 rounded-sm px-1.5 text-sm font-semibold text-fg-muted transition-colors duration-(--duration-fast) ease-out hover:bg-glass-hover hover:text-fg"
        >
          <ChevronLeft aria-hidden className="shrink-0" />
          <span className="truncate">{t('shell.back', { name: back.name })}</span>
        </Link>
        <h2 className="px-2 pt-1 font-display text-xl font-semibold tracking-heading">
          {t('shell.title')}
        </h2>
        <button
          type="button"
          onClick={() => setSettingsSearchOpen(true)}
          className={cn(
            'mt-1 flex h-(--control-md) w-full cursor-pointer items-center gap-2 rounded-sm bg-glass-control pr-1.5 pl-2 shadow-[inset_0_0_0_1px_var(--glass-border)]',
            'text-left text-sm text-fg-subtle transition-colors duration-(--duration-fast) ease-out hover:bg-glass-selected hover:text-fg-muted',
          )}
        >
          <Search aria-hidden />
          <span className="flex-1">{t('shell.search.trigger')}</span>
          <Kbd>{`${modKeyLabel()},`}</Kbd>
        </button>
      </div>
      <nav
        aria-label={t('shell.index')}
        onKeyDown={arrowKeys}
        className="min-h-0 flex-1 overflow-x-hidden overflow-y-auto px-2 pt-1 pb-3"
      >
        <IndexGroups place={place} appWorkspace={appWorkspace} />
      </nav>
    </div>
  )
}

function IndexGroups({
  place,
  appWorkspace,
}: {
  place: SettingsPlace | null
  appWorkspace: Workspace
}) {
  const { t } = useTranslation('settings')
  const me = useMe().data!.user
  const workspaces = useWorkspaces()
  const current = (scope: string, section: string) =>
    place?.scope === scope && 'section' in place && place.section === section
  return (
    <>
      <div className="mt-2">
        <GroupHead
          icon={<Avatar name={me.name} userId={me.id} size="xs" decorative />}
          name={t('shell.groups.you')}
          scope={t('shell.groupScope.you', { count: workspaces.length })}
        />
        <div className="grid grid-cols-1 gap-px">
          {YOU_SECTIONS.map((section) => (
            <Row
              key={section}
              to={settingsPaths.you(section)}
              current={current('you', section)}
              icon={<SectionIcon scope="you" section={section} />}
            >
              {t(`shell.you.${section}`)}
            </Row>
          ))}
        </div>
      </div>
      <WorkspacesGroup place={place} appWorkspace={appWorkspace} />
      {me.is_instance_admin ? (
        <div className="mt-5">
          <GroupHead
            icon={<ServerCog aria-hidden className="size-3.5" />}
            name={t('shell.groups.server')}
            scope={t('shell.groupScope.server')}
          />
          <div className="grid grid-cols-1 gap-px">
            {SERVER_SECTIONS.map((section) => (
              <Row
                key={section}
                to={settingsPaths.server(section)}
                current={current('server', section)}
                icon={<SectionIcon scope="server" section={section} />}
              >
                {t(`shell.server.${section}`)}
              </Row>
            ))}
          </div>
        </div>
      ) : null}
    </>
  )
}

/** The workspace whose pages are open in the index: the one on screen, else the one in use. */
export function useOpenWorkspace(place: SettingsPlace | null, appWorkspace: Workspace) {
  const workspaces = useWorkspaces()
  const slug = placeWorkspace(place)
  return workspaces.find((workspace) => workspace.slug === slug) ?? appWorkspace
}

function WorkspacesGroup({
  place,
  appWorkspace,
}: {
  place: SettingsPlace | null
  appWorkspace: Workspace
}) {
  const { t } = useTranslation('settings')
  const label = useWorkspaceLabel()
  const workspaces = useWorkspaces()
  const open = useOpenWorkspace(place, appWorkspace)
  const [folded, setFolded] = useState<string | null>(null)
  const [all, setAll] = useState(false)
  const [filter, setFilter] = useState('')
  const many = workspaces.length > RECENT_WORKSPACES
  const recent = many ? recentFirst(workspaces, recentWorkspaces(), appWorkspace) : workspaces
  const shown =
    many && !all && !recent.some((workspace) => workspace.id === open.id)
      ? [...recent, open]
      : recent
  const bodyInRecent = shown.some((workspace) => workspace.id === open.id)
  const words = normalise(filter).trim()
  const listed = workspaces.filter(
    (workspace) => !words || normalise(label(workspace)).includes(words),
  )

  const row = (workspace: Workspace, withBody: boolean) => (
    <WorkspaceRow
      key={workspace.id}
      workspace={workspace}
      place={place}
      expanded={workspace.id === open.id && folded !== workspace.id}
      selected={workspace.id === open.id}
      withBody={withBody}
      onToggle={() => setFolded(folded === workspace.id ? null : workspace.id)}
    />
  )

  return (
    <div className="mt-5">
      <GroupHead
        icon={<Users aria-hidden className="size-3.5" />}
        name={t('shell.groups.workspaces')}
        scope={t('shell.groupScope.workspaces')}
      />
      {many ? <Sub>{t('shell.recent')}</Sub> : null}
      <div className="grid grid-cols-1 gap-px">
        {shown.map((workspace) => row(workspace, true))}
        {many ? (
          <>
            <button
              type="button"
              aria-expanded={all}
              aria-controls="settings-all-workspaces"
              onClick={() => {
                setAll(!all)
                setFilter('')
              }}
              className={cn(rowClasses, 'w-full cursor-pointer text-left')}
            >
              <ChevronRight
                aria-hidden
                className={cn(
                  iconSm,
                  'transition-transform duration-(--duration-fast)',
                  all && 'rotate-90',
                )}
              />
              <span className="flex-1">{t('shell.allWorkspaces')}</span>
              <span className="text-xs font-normal text-fg-subtle">{workspaces.length}</span>
            </button>
            {all ? (
              <div
                id="settings-all-workspaces"
                className="relative ml-4 grid grid-cols-1 gap-px pl-2 before:absolute before:inset-y-0.5 before:left-0 before:w-px before:bg-glass-divider"
              >
                <SearchField
                  label={t('shell.filterWorkspaces', { count: workspaces.length })}
                  placeholder={t('shell.filterWorkspaces', { count: workspaces.length })}
                  value={filter}
                  onValueChange={setFilter}
                  autoFocus
                  className="my-1"
                />
                {listed.length ? (
                  listed.map((workspace) => row(workspace, !bodyInRecent))
                ) : (
                  <p className="px-2 py-1.5 text-xs text-fg-subtle">
                    {t('shell.noWorkspace', { query: filter.trim() })}
                  </p>
                )}
              </div>
            ) : null}
          </>
        ) : null}
        <Row
          to={settingsPaths.trash}
          current={place?.scope === 'trash'}
          icon={<Trash2 aria-hidden className={iconSm} />}
        >
          {t('trash.title')}
        </Row>
      </div>
    </div>
  )
}

function WorkspaceRow({
  workspace,
  place,
  expanded,
  selected,
  withBody,
  onToggle,
}: {
  workspace: Workspace
  place: SettingsPlace | null
  expanded: boolean
  selected: boolean
  withBody: boolean
  onToggle: () => void
}) {
  const label = useWorkspaceLabel()
  const role = useRole()
  const inside = selected && placeWorkspace(place) === workspace.slug
  const bodyId = `settings-workspace-${workspace.id}`
  return (
    <>
      <Link
        to={settingsPaths.workspace(workspace.slug)}
        aria-expanded={expanded}
        aria-controls={expanded && withBody ? bodyId : undefined}
        onClick={(event) => {
          // On its own pages, the open workspace folds and unfolds; elsewhere it opens.
          if (inside) {
            event.preventDefault()
            onToggle()
          } else if (selected && !expanded) {
            onToggle()
          }
        }}
        className={cn(rowClasses, expanded && 'bg-glass-hover', selected && 'text-fg')}
      >
        <Avatar name={label(workspace)} icon={workspace.icon} size="xs" shape="square" decorative />
        <span className="min-w-0 flex-1 truncate">{label(workspace)}</span>
        <span className="shrink-0 text-xs font-normal text-fg-subtle">{role(workspace)}</span>
      </Link>
      {expanded && withBody ? (
        <WorkspaceBody id={bodyId} workspace={workspace} place={place} />
      ) : null}
    </>
  )
}

function WorkspaceBody({
  id,
  workspace,
  place,
}: {
  id: string
  workspace: Workspace
  place: SettingsPlace | null
}) {
  const { t } = useTranslation('settings')
  const on = (section: WorkspaceSection) =>
    place?.scope === 'workspace' && place.workspace === workspace.slug && place.section === section
  return (
    <div id={id} className="mb-2 grid grid-cols-1 gap-px">
      {workspaceSections(workspace).map((section) => (
        <Row
          key={section}
          to={settingsPaths.workspace(workspace.slug, section)}
          current={on(section)}
          icon={<SectionIcon scope="workspace" section={section} />}
          locked={workspaceAccess(workspace, section) !== 'edit'}
          showReadOnly={section === 'pages' && workspaceAccess(workspace, section) === 'read'}
          className="pl-6"
        >
          {t(`shell.workspace.${section}`)}
        </Row>
      ))}
      {workspace.role === 'guest' ? (
        <p className="py-1 pr-2 pl-6 text-xs text-fg-subtle">{t('shell.guestNote')}</p>
      ) : null}
      {showsProjects(workspace) ? <ProjectsBlock workspace={workspace} place={place} /> : null}
    </div>
  )
}

function ProjectsBlock({
  workspace,
  place,
}: {
  workspace: Workspace
  place: SettingsPlace | null
}) {
  const { t, i18n } = useTranslation('settings')
  const label = useWorkspaceLabel()
  const projects = useProjects(workspace.id).data ?? []
  const currentSlug =
    place?.scope === 'project' && place.workspace === workspace.slug ? place.project : undefined
  const recent = recentProjectsOf(projects, recentProjects(workspace.slug))
  const currentProject = projects.find((project) => project.slug === currentSlug)
  const hidden = currentProject && !recent.some((project) => project.id === currentProject.id)
  const [all, setAll] = useState(Boolean(hidden))
  const [readOnly, setReadOnly] = useState(
    Boolean(hidden && projectAccess(currentProject) !== 'edit'),
  )
  const [filter, setFilter] = useState('')
  const lists = projectLists(projects, filter, i18n.language)

  const projectRow = (project: Project) => (
    <Row
      key={project.id}
      to={settingsPaths.project(workspace.slug, project.slug)}
      current={project.slug === currentSlug}
      icon={<Avatar name={project.name} icon={project.icon} size="xs" shape="square" decorative />}
      showReadOnly={projectAccess(project) !== 'edit'}
      className="pl-6"
    >
      {project.name}
    </Row>
  )

  return (
    <div className="grid grid-cols-1 gap-px">
      <Sub className="grid pt-2.5 pl-6 text-fg-muted">
        {t('shell.projectsOf', { name: label(workspace) })}
        {workspace.kind === 'personal' ? null : (
          <span className="font-normal text-fg-subtle">{t('shell.projectsScope')}</span>
        )}
      </Sub>
      {recent.map(projectRow)}
      {projects.length ? (
        <button
          type="button"
          aria-expanded={all}
          aria-controls={`settings-projects-${workspace.id}`}
          onClick={() => {
            setAll(!all)
            setFilter('')
          }}
          className={cn(rowClasses, 'w-full cursor-pointer pl-6 text-left')}
        >
          <ChevronRight
            aria-hidden
            className={cn(
              iconSm,
              'transition-transform duration-(--duration-fast)',
              all && 'rotate-90',
            )}
          />
          <span className="flex-1">{t('shell.allProjects')}</span>
          <span className="text-xs font-normal text-fg-subtle">{projects.length}</span>
        </button>
      ) : null}
      {all ? (
        <div
          id={`settings-projects-${workspace.id}`}
          className="relative ml-8 grid grid-cols-1 gap-px pl-2 before:absolute before:inset-y-0.5 before:left-0 before:w-px before:bg-glass-divider"
        >
          <SearchField
            label={t('shell.filterProjects', { count: projects.length })}
            placeholder={t('shell.filterProjects', { count: projects.length })}
            value={filter}
            onValueChange={setFilter}
            className="my-1"
          />
          {lists.editable.map(projectRow)}
          {readOnly && lists.readOnly.length ? (
            <>
              <Sub>{t('shell.readOnlyGroup')}</Sub>
              {lists.readOnly.map(projectRow)}
            </>
          ) : null}
          {!lists.editable.length && !(readOnly && lists.readOnly.length) ? (
            <p className="px-2 py-1.5 text-xs leading-snug whitespace-normal text-fg-subtle">
              {filter.trim()
                ? t('shell.noProjectMatch', { query: filter.trim() })
                : t('shell.noManageable', { name: label(workspace) })}{' '}
              {lists.readOnly.length && !readOnly ? (
                <button
                  type="button"
                  onClick={() => setReadOnly(true)}
                  className="cursor-pointer font-semibold text-secondary-text hover:underline"
                >
                  {t('shell.showThem')}
                </button>
              ) : null}
            </p>
          ) : null}
          {lists.readOnlyTotal ? (
            <Switch
              checked={readOnly}
              onCheckedChange={setReadOnly}
              label={t('shell.showReadOnly', { count: lists.readOnlyTotal })}
              className="mx-2 mt-2 mb-1 text-xs text-fg-muted"
            />
          ) : null}
        </div>
      ) : null}
    </div>
  )
}

// --- On a phone: the same groups as a list on the page ----------------------------

function ListRow({
  to,
  icon,
  children,
  meta,
  sub,
  onClick,
  expanded,
}: {
  to?: string
  icon: ReactNode
  children: ReactNode
  meta?: ReactNode
  sub?: boolean
  onClick?: () => void
  expanded?: boolean
}) {
  const inner = (
    <>
      <span className="grid size-6 shrink-0 place-items-center text-fg-subtle">{icon}</span>
      <span className="grid min-w-0 flex-1 leading-tight">
        <span className="truncate font-semibold">{children}</span>
        {meta ? <span className="truncate text-xs text-fg-subtle">{meta}</span> : null}
      </span>
      <ChevronRight
        aria-hidden
        className={cn(
          iconSm,
          'shrink-0 text-fg-subtle transition-transform',
          expanded && 'rotate-90',
        )}
      />
    </>
  )
  const classes = cn(
    'flex min-h-12 w-full cursor-pointer items-center gap-3 border-b border-border py-2 text-left text-sm',
    sub && 'pl-6',
  )
  return to ? (
    <Link to={to} className={classes}>
      {inner}
    </Link>
  ) : (
    <button type="button" onClick={onClick} aria-expanded={expanded} className={classes}>
      {inner}
    </button>
  )
}

function ListGroup({
  name,
  scope,
  children,
}: {
  name: string
  scope: string
  children: ReactNode
}) {
  return (
    <section className="mt-6">
      <h2 className="font-display text-lg font-semibold tracking-heading">{name}</h2>
      <p className="text-xs text-fg-subtle">{scope}</p>
      <div className="mt-1 border-t border-border">{children}</div>
    </section>
  )
}

/** Settings on a phone: the groups of the index as a list, one page at a time. */
export function SettingsHome({ appWorkspace }: { appWorkspace: Workspace }) {
  const { t } = useTranslation('settings')
  const label = useWorkspaceLabel()
  const role = useRole()
  const me = useMe().data!.user
  const workspaces = useWorkspaces()
  const { search } = useLocation()
  const asked = new URLSearchParams(search).get('w')
  const start = workspaces.find((workspace) => workspace.slug === asked) ?? appWorkspace
  const [open, setOpen] = useState<string | null>(start.id)
  const many = workspaces.length > RECENT_WORKSPACES
  const recent = many ? recentFirst(workspaces, recentWorkspaces(), start) : workspaces
  const shown = recent.some((workspace) => workspace.id === start.id) ? recent : [...recent, start]
  const back = useBack(appWorkspace)

  return (
    <div className="mx-auto w-full max-w-200 px-5 pt-3 pb-16">
      <Link
        to={back.to}
        className="mb-3 inline-flex h-8 max-w-full items-center gap-1 rounded-sm pr-2 text-sm font-semibold text-fg-muted hover:text-fg"
      >
        <ChevronLeft aria-hidden className="shrink-0" />
        <span className="truncate">{t('shell.back', { name: back.name })}</span>
      </Link>
      <h1 className="font-display text-3xl leading-tight font-bold tracking-display">
        {t('shell.title')}
      </h1>
      <button
        type="button"
        onClick={() => setSettingsSearchOpen(true)}
        className="mt-4 flex h-10 w-full cursor-pointer items-center gap-2 rounded-md bg-raised px-3 text-left text-sm text-fg-subtle shadow-[inset_0_0_0_1px_var(--color-border-strong)]"
      >
        <Search aria-hidden />
        {t('shell.search.trigger')}
      </button>
      <ListGroup
        name={t('shell.groups.you')}
        scope={t('shell.groupScope.you', { count: workspaces.length })}
      >
        {YOU_SECTIONS.map((section) => (
          <ListRow
            key={section}
            to={settingsPaths.you(section)}
            icon={<SectionIcon scope="you" section={section} />}
          >
            {t(`shell.you.${section}`)}
          </ListRow>
        ))}
      </ListGroup>
      <ListGroup name={t('shell.groups.workspaces')} scope={t('shell.groupScope.workspaces')}>
        {shown.map((workspace) => (
          <div key={workspace.id}>
            <ListRow
              icon={
                <Avatar
                  name={label(workspace)}
                  icon={workspace.icon}
                  size="md"
                  shape="square"
                  decorative
                />
              }
              meta={role(workspace)}
              expanded={open === workspace.id}
              onClick={() => setOpen(open === workspace.id ? null : workspace.id)}
            >
              {label(workspace)}
            </ListRow>
            {open === workspace.id ? <PhoneWorkspaceBody workspace={workspace} /> : null}
          </div>
        ))}
        {many ? (
          <ListRow
            to={settingsPaths.spaces}
            icon={<Users aria-hidden />}
            meta={String(workspaces.length)}
          >
            {t('shell.allWorkspaces')}
          </ListRow>
        ) : null}
        <ListRow to={settingsPaths.trash} icon={<Trash2 aria-hidden />}>
          {t('trash.title')}
        </ListRow>
      </ListGroup>
      {me.is_instance_admin ? (
        <ListGroup name={t('shell.groups.server')} scope={t('shell.groupScope.server')}>
          {SERVER_SECTIONS.map((section) => (
            <ListRow
              key={section}
              to={settingsPaths.server(section)}
              icon={<SectionIcon scope="server" section={section} />}
            >
              {t(`shell.server.${section}`)}
            </ListRow>
          ))}
        </ListGroup>
      ) : null}
    </div>
  )
}

function PhoneWorkspaceBody({ workspace }: { workspace: Workspace }) {
  const { t } = useTranslation('settings')
  const label = useWorkspaceLabel()
  const projects = useProjects(showsProjects(workspace) ? workspace.id : undefined).data ?? []
  const recent = recentProjectsOf(projects, recentProjects(workspace.slug))
  return (
    <>
      {workspaceSections(workspace).map((section) => (
        <ListRow
          key={section}
          sub
          to={settingsPaths.workspace(workspace.slug, section)}
          icon={<SectionIcon scope="workspace" section={section} />}
          meta={workspaceAccess(workspace, section) !== 'edit' ? t('shell.readOnly') : undefined}
        >
          {t(`shell.workspace.${section}`)}
        </ListRow>
      ))}
      {showsProjects(workspace) ? (
        <>
          <p className="border-b border-border pt-3 pb-1 pl-6 text-xs font-semibold text-fg-muted">
            {t('shell.projectsOf', { name: label(workspace) })}{' '}
            {workspace.kind === 'personal' ? null : (
              <span className="font-normal text-fg-subtle">· {t('shell.projectsScope')}</span>
            )}
          </p>
          {recent.map((project) => (
            <ListRow
              key={project.id}
              sub
              to={settingsPaths.project(workspace.slug, project.slug)}
              icon={
                <Avatar
                  name={project.name}
                  icon={project.icon}
                  size="sm"
                  shape="square"
                  decorative
                />
              }
              meta={projectAccess(project) !== 'edit' ? t('shell.readOnly') : undefined}
            >
              {project.name}
            </ListRow>
          ))}
          {projects.length ? (
            <ListRow
              sub
              to={settingsPaths.projects(workspace.slug)}
              icon={<SectionIcon scope="workspace" section="data" />}
              meta={String(projects.length)}
            >
              {t('shell.allProjects')}
            </ListRow>
          ) : null}
        </>
      ) : null}
    </>
  )
}
