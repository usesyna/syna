import { useQueries } from '@tanstack/react-query'
import { Plus } from 'lucide-react'
import { useContext, useId } from 'react'
import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useNavigate } from 'react-router'
import { isAdminRole, useLevels, useMe, useProjects } from '@/api/hooks'
import type { Level, Project } from '@/api/hooks'
import { LevelTag } from '@/components/LevelTag'
import { LoadError } from '@/components/LoadError'
import { Button } from '@/components/ui/Button'
import { DotSeparator } from '@/components/ui/Citation'
import { Skeleton } from '@/components/ui/Skeleton'
import { Tooltip } from '@/components/ui/Tooltip'
import { WorkspaceMark } from '@/features/home/WorkspaceMark'
import { useShortcuts } from '@/features/memories/keys'
import { useProjectScope, useScopedTitle } from '@/features/projects/scope'
import {
  ShellPageContext,
  TopBarSlot,
  useCurrentWorkspace,
} from '@/features/shell/WorkspaceContext'
import { WhoMay } from '@/features/settings/WhoMay'
import { useWorkspaceLabel } from '@/features/shell/workspaceLabel'
import { cn } from '@/lib/cn'
import { formatNumber } from '@/lib/format'
import {
  fetchConnections,
  sourceKeys,
  useConnections,
  useInstanceConnections,
  useOverview,
  useRoutingCounts,
  useWorkspaceRoutingRules,
  useWorkspaceUnrouted,
} from './api'
import type { Connection, Overview } from './api'
import { canManage } from './access'
import { Catalogue } from './CatalogPage'
import { ConnectionActions } from './ConnectionActions'
import { sortConnections } from './health'
import { InstanceSourceList } from './InstanceSources'
import { UnroutedSection, WorkspaceRulesSection } from './Routing'
import {
  ConnectorGlyph,
  HealthLabel,
  ProblemNote,
  When,
  gutter,
  useConnectorName,
  useHealthSentence,
  useNow,
} from './parts'
import { sourcePaths } from './paths'
import { connectionGroups, connectionPath, sourcesTab, useWaitingIn, waitingIn } from './scope'

/**
 * The Sources tab: on a project's page the sources that import into it, on "All
 * projects" every source the person may see, each named with its project; with every
 * workspace in the sidebar, those of every workspace.
 */
export function SourcesPage() {
  const all = useContext(ShellPageContext)?.allWorkspaces
  const scope = useProjectScope()
  return all && !scope ? <AllSources /> : <WorkspaceSources />
}

/**
 * The sources of every workspace the person can see: those of the whole instance first, for
 * instance admins, then those of each workspace, in it.
 */
function AllSources() {
  const { t } = useTranslation('sources')
  const shell = useContext(ShellPageContext)!
  const { canCreate, createPath } = useNewSource()
  const me = useMe().data
  const label = useWorkspaceLabel()
  const spaces = (me?.workspaces ?? []).filter((workspace) => workspace.role !== 'guest')
  const instanceAdmin = Boolean(me?.user.is_instance_admin)
  const instance = useInstanceConnections(instanceAdmin)
  // Cached from before a demotion, the instance sources are no longer theirs to see.
  const instanceSources = instanceAdmin ? instance.data : undefined
  const counts = useRoutingCounts(true).data
  const lists = useQueries({
    queries: spaces.map((workspace) => ({
      queryKey: sourceKeys.list(workspace.id),
      queryFn: () => fetchConnections(workspace.id),
      staleTime: 30_000,
    })),
  })
  useScopedTitle(t('title'))
  const pending = lists.some((query) => query.isPending) || (instanceAdmin && instance.isPending)
  const failed = [...(instanceAdmin ? [instance] : []), ...lists].find((query) => query.isError)
  // Instance sources are listed once, above the workspaces.
  const groups = spaces
    .map((workspace, index) => ({
      workspace,
      connections: (lists[index]?.data ?? []).filter(
        (connection) => connection.scope !== 'instance',
      ),
    }))
    .filter((group) => group.connections.length > 0)
  const none = !pending && !failed && !instanceSources?.length && groups.length === 0
  return (
    <div className="pb-16">
      <header className={cn(gutter, 'pt-6')}>
        <h2 className="sr-only">{t('title')}</h2>
        {none ? null : (
          <p className="max-w-[62ch] text-sm text-fg-muted">{t('instance.allLead')}</p>
        )}
      </header>
      {canCreate && !none ? <ConnectSource path={createPath} /> : null}
      <div className="mt-6 grid gap-12">
        {pending ? (
          <RowsLoading />
        ) : failed ? (
          <div className={gutter}>
            <LoadError
              error={failed.error}
              onRetry={() => void failed.refetch()}
              className="p-0 sm:p-0"
            />
          </div>
        ) : none ? (
          <EmptySources canCreate={canCreate} project={null} />
        ) : null}
        {!pending && instanceSources?.length ? (
          <section aria-labelledby="sources-all-instance">
            <GroupHead
              id="sources-all-instance"
              title={t('groups.instance')}
              help={t('groups.instanceHelp')}
            />
            <div className={gutter}>
              <InstanceSourceList connections={instanceSources} />
            </div>
          </section>
        ) : null}
        {pending
          ? null
          : groups.map(({ workspace, connections }) => (
              <section key={workspace.id} aria-label={label(workspace)}>
                <p className={cn(gutter, 'mb-4 flex items-center gap-2 text-sm font-semibold')}>
                  <WorkspaceMark workspace={workspace} />
                  {label(workspace)}
                </p>
                {/* The rows open and act on their source in its own workspace. */}
                <ShellPageContext.Provider value={{ ...shell, workspace }}>
                  <ConnectionGroups
                    connections={connections}
                    scoped={false}
                    waiting={waitingIn(counts, workspace.id)}
                  />
                </ShellPageContext.Provider>
              </section>
            ))}
      </div>
    </div>
  )
}

/** Where a new source starts: in the project, or in the workspace of the page. */
function useNewSource() {
  const workspace = useCurrentWorkspace()
  const navigate = useNavigate()
  const scope = useProjectScope()
  const projects = useProjects(workspace.id).data ?? []
  const canCreate = sourcesTab(workspace, [], projects, scope ?? undefined).canAdd
  const createPath = sourcePaths.catalogue(workspace.slug, scope?.slug)
  useShortcuts({ c: () => void navigate(createPath) }, canCreate)
  return { canCreate, createPath }
}

function ConnectSource({ path }: { path: string }) {
  const { t } = useTranslation('sources')
  return (
    <TopBarSlot slot="actions">
      <Tooltip content={t('home.connect')} shortcut="c">
        <Button asChild variant="primary" size="sm">
          <Link to={path}>
            <Plus aria-hidden />
            {t('home.connect')}
          </Link>
        </Button>
      </Tooltip>
    </TopBarSlot>
  )
}

function WorkspaceSources() {
  const { t } = useTranslation('sources')
  const workspace = useCurrentWorkspace()
  const scope = useProjectScope()
  const connections = useConnections(workspace.id)
  const isAdmin = workspace.kind === 'company' && isAdminRole(workspace.role)
  const overview = useOverview(workspace.id, isAdmin && !scope)
  const incoming = useWorkspaceRoutingRules(workspace.id, isAdmin && !scope)
  const unrouted = useWorkspaceUnrouted(workspace.id, isAdmin && !scope)
  // On a project's tab too: the rows say what of theirs waits to be sorted.
  const waiting = useWaitingIn(workspace)
  const { canCreate, createPath } = useNewSource()
  useScopedTitle(t('title'))

  const list = (connections.data ?? []).filter(
    (connection) => !scope || connection.project_id === scope.id,
  )
  const empty = connections.isSuccess && list.length === 0

  return (
    <div className="pb-16">
      <header className={cn(gutter, 'pt-6')}>
        <h2 className="sr-only">{t('title')}</h2>
        {empty ? null : (
          <p className="max-w-[62ch] text-sm text-fg-muted">
            {scope ? t('leadProject', { name: scope.name }) : t('lead')}
          </p>
        )}
      </header>
      {canCreate && !empty ? <ConnectSource path={createPath} /> : null}
      <div className={empty ? undefined : 'mt-6'}>
        {connections.isPending ? (
          <RowsLoading />
        ) : connections.isError ? (
          <div className={gutter}>
            <LoadError
              error={connections.error}
              onRetry={connections.refetch}
              className="p-0 sm:p-0"
            />
          </div>
        ) : empty ? (
          <EmptySources canCreate={canCreate} project={scope} />
        ) : (
          <>
            {isAdmin && !scope && overview.data ? <AdminOverview overview={overview.data} /> : null}
            <ConnectionGroups connections={list} scoped={Boolean(scope)} waiting={waiting} />
          </>
        )}
        {/* What sources of the whole instance, or of other workspaces, send here. */}
        {unrouted.data?.length ? (
          <div className={cn(gutter, 'mt-12')}>
            <UnroutedSection
              items={unrouted.data}
              lead={t('unrouted.leadWorkspace')}
              ruleHref={(item) =>
                item.manageable
                  ? `${sourcePaths.connection(workspace.slug, item.connection_id)}?tab=routing&from=${item.id}`
                  : undefined
              }
            />
          </div>
        ) : null}
        {incoming.data?.length ? (
          <div className={cn(gutter, 'mt-12')}>
            <WorkspaceRulesSection rules={incoming.data} />
          </div>
        ) : null}
      </div>
    </div>
  )
}

function RowsLoading() {
  const { t } = useTranslation()
  return (
    <div aria-busy className="border-t border-border-strong">
      <span className="sr-only">{t('ui.loading')}</span>
      {[0, 1, 2].map((index) => (
        <div
          key={index}
          className={cn(gutter, 'flex h-16 items-center gap-3 border-b border-border')}
          style={{ opacity: 1 - index * 0.2 }}
        >
          <Skeleton className="size-7 rounded-sm" />
          <div className="grid flex-1 gap-2">
            <Skeleton className="h-3 w-1/3" />
            <Skeleton className="h-2 w-1/4" />
          </div>
        </div>
      ))}
    </div>
  )
}

/** No connection yet: what a source is, and the catalogue right there. */
function EmptySources({ canCreate, project }: { canCreate: boolean; project: Project | null }) {
  const workspace = useCurrentWorkspace()
  const { t } = useTranslation('sources')
  return (
    <div className={cn(gutter, 'grid gap-8')}>
      <div className="max-w-(--measure)">
        <h3 className="font-display text-xl font-semibold tracking-heading">
          {project ? t('empty.titleProject', { name: project.name }) : t('empty.title')}
        </h3>
        <p className="mt-1 text-fg-muted">{t('empty.body')}</p>
        {canCreate ? null : (
          <WhoMay
            workspace={workspace}
            action="personal_sources"
            className="mt-3 text-sm text-fg-subtle"
          />
        )}
      </div>
      {canCreate ? <Catalogue compact /> : null}
    </div>
  )
}

/** For admins: how the shared connections are doing, at a glance. */
function AdminOverview({ overview }: { overview: Overview }) {
  const { t, i18n } = useTranslation('sources')
  const shared = Object.values(overview.shared).reduce((sum, count) => sum + count, 0)
  const personal = Object.values(overview.personal).reduce((sum, count) => sum + count, 0)
  const attention = overview.attention.length
  const stats = [
    { label: t('overview.shared'), value: shared },
    { label: t('overview.attention'), value: attention, alert: attention > 0 },
    {
      label: t('overview.failedRuns'),
      value: overview.failed_runs_24h,
      alert: overview.failed_runs_24h > 0,
    },
    { label: t('overview.personal'), value: personal },
  ]
  return (
    <section aria-label={t('overview.label')} className={cn(gutter, 'mb-8')}>
      <dl className="flex flex-wrap gap-x-8 gap-y-3">
        {stats.map((stat) => (
          <div key={stat.label} className="grid gap-0.5">
            <dt className="text-xs font-semibold text-fg-subtle">{stat.label}</dt>
            <dd
              className={cn(
                'font-display text-xl leading-tight font-semibold tabular-nums',
                stat.alert ? 'text-danger-text' : 'text-fg',
              )}
            >
              {formatNumber(stat.value, i18n.language)}
            </dd>
          </div>
        ))}
      </dl>
      <p className="mt-3 max-w-[62ch] text-xs text-fg-subtle">{t('overview.personalNote')}</p>
    </section>
  )
}

// One line per source: name, connector and project; then level, state, last
// import and what to do. Rows share the columns of the list (subgrid), so the
// actions column is as wide as its widest button. On a phone the state moves
// under the name and the main action under the problem, so the text keeps the
// width of the row.
const columns =
  'grid grid-cols-[minmax(0,1fr)_auto] gap-x-4 @3xl:grid-cols-[minmax(0,1fr)_7.5rem_10rem_7.5rem_auto]'
const row = 'col-span-full grid grid-cols-subgrid'

function ConnectionGroups({
  connections,
  scoped,
  waiting,
}: {
  connections: Connection[]
  scoped: boolean
  waiting: Map<string, number>
}) {
  const { t } = useTranslation('sources')
  const workspace = useCurrentWorkspace()
  const userId = useMe().data?.user.id
  const projects = useProjects(workspace.id).data ?? []
  const levels = useLevels(workspace.id).data ?? []
  const now = useNow()
  const id = useId()
  const viewer = { role: workspace.role, kind: workspace.kind, userId }
  // Header and rows of one group, on the columns of the whole list.
  const rows = (items: Connection[], label: ReactNode) => (
    <>
      <div
        className={cn(
          gutter,
          row,
          'sticky top-0 z-1 h-8 items-center border-b border-border-strong bg-surface text-xs font-semibold text-fg-subtle',
        )}
      >
        <span className="truncate">{label}</span>
        <span aria-hidden className="hidden @3xl:block">
          {t('list.level')}
        </span>
        <span aria-hidden className="hidden @3xl:block">
          {t('list.status')}
        </span>
        <span aria-hidden className="hidden text-right @3xl:block">
          {t('meta.lastSuccess')}
        </span>
      </div>
      <ul className={row}>
        {sortConnections(items).map((connection) => (
          <ConnectionRow
            key={connection.id}
            connection={connection}
            projects={projects}
            levels={levels}
            now={now}
            manage={canManage(connection, viewer)}
            scoped={scoped}
            waiting={waiting.get(connection.id) ?? 0}
          />
        ))}
      </ul>
    </>
  )
  if (workspace.kind === 'personal') {
    return (
      <div className="@container">
        <div className={columns}>
          {rows(connections, t('list.count', { count: connections.length }))}
        </div>
      </div>
    )
  }
  const { instance, shared, personal } = connectionGroups(connections)
  // The groups share one grid, so their columns line up.
  return (
    <div className="@container">
      <div className={cn(columns, 'gap-y-10')}>
        {instance.length > 0 ? (
          <section aria-labelledby={`${id}-instance`} className={cn(row, 'content-start')}>
            <GroupHead
              id={`${id}-instance`}
              title={t('groups.instance')}
              help={t('groups.instanceHelp')}
            />
            {rows(instance, t('list.count', { count: instance.length }))}
          </section>
        ) : null}
        {shared.length > 0 ? (
          <section aria-labelledby={`${id}-shared`} className={cn(row, 'content-start')}>
            <GroupHead
              id={`${id}-shared`}
              title={t('groups.shared')}
              help={t('groups.sharedHelp')}
            />
            {rows(shared, t('list.count', { count: shared.length }))}
          </section>
        ) : null}
        {personal.length > 0 ? (
          <section aria-labelledby={`${id}-personal`} className={cn(row, 'content-start')}>
            <GroupHead
              id={`${id}-personal`}
              title={t('groups.personal')}
              help={t('groups.personalHelp')}
            />
            {rows(personal, t('list.count', { count: personal.length }))}
          </section>
        ) : null}
      </div>
    </div>
  )
}

function GroupHead({ id, title, help }: { id: string; title: string; help: string }) {
  return (
    <div className={cn(gutter, 'col-span-full mb-2 flex flex-wrap items-baseline gap-x-3')}>
      <h2 id={id} className="font-display text-lg font-semibold tracking-heading">
        {title}
      </h2>
      <p className="text-sm text-fg-subtle">{help}</p>
    </div>
  )
}

interface ConnectionRowProps {
  connection: Connection
  projects: Project[]
  levels: Level[]
  now: number
  manage: boolean
  /** On a project's tab: the project goes without saying. */
  scoped: boolean
  /** Items of it that wait to be sorted. */
  waiting: number
}

function ConnectionRow({
  connection,
  projects,
  levels,
  now,
  manage,
  scoped,
  waiting,
}: ConnectionRowProps) {
  const { t, i18n } = useTranslation('sources')
  const workspace = useCurrentWorkspace()
  const connectorName = useConnectorName()
  const sentence = useHealthSentence()
  const { health } = connection
  const project = projects.find((item) => item.id === connection.project_id)
  const level = levels.find((item) => item.rank === connection.level_rank)
  const href = connectionPath(workspace.slug, connection, projects, {
    draft: connection.state === 'draft' && manage,
  })
  const items =
    connection.state !== 'draft'
      ? t('meta.items', {
          count: health.item_count,
          formatted: formatNumber(health.item_count, i18n.language),
        })
      : null
  const next =
    health.next_sync_at && connection.state === 'active' && !health.running ? (
      <span>
        {t('meta.nextRun')} <When value={health.next_sync_at} now={now} />
      </span>
    ) : null
  const last = health.last_success_at ? <When value={health.last_success_at} now={now} /> : null
  const problem = health.problem && connection.state !== 'draft' ? health.problem : null

  return (
    <li
      className={cn(
        gutter,
        row,
        'group/row relative items-center gap-y-2 border-b border-border py-3 text-sm',
        'transition-colors duration-(--duration-fast) ease-out hover:bg-subtle has-[a:focus-visible]:bg-subtle',
      )}
    >
      <div className="flex min-w-0 items-center gap-3">
        <ConnectorGlyph connector={connection.connector} size="sm" />
        <div className="grid min-w-0 leading-snug">
          <Link
            to={href}
            className="truncate text-md font-semibold text-fg outline-none after:absolute after:inset-0 after:content-[''] focus-visible:after:shadow-[inset_2px_0_0_var(--color-focus)]"
          >
            {connection.name}
          </Link>
          <span className="flex min-w-0 items-center gap-1.5 text-xs text-fg-subtle">
            {[
              connectorName(connection.connector, connection.connector_name),
              scoped
                ? null
                : (project?.name ??
                  // A source of the whole instance files by its rules, not into one project.
                  (connection.scope === 'instance'
                    ? t('target.byRules')
                    : t('target.unknownProject'))),
              connection.private ? t('target.onlyYou') : null,
            ]
              .filter(Boolean)
              .map((part, index) => (
                <span key={index} className="flex min-w-0 items-center gap-1.5 truncate">
                  {index ? <DotSeparator /> : null}
                  <span className="truncate">{part}</span>
                </span>
              ))}
          </span>
        </div>
      </div>

      {/* Level, state and last import: columns on wide rows, one line under the name on a phone. */}
      <div className="col-span-full flex flex-wrap items-center gap-x-3 gap-y-1 pl-10 text-xs text-fg-subtle tabular-nums @3xl:contents">
        <span className="@3xl:col-start-2 @3xl:row-start-1">
          {level ? <LevelTag level={level} plain /> : null}
        </span>
        <span className="flex min-w-0 flex-wrap items-center gap-x-3 gap-y-1 @max-3xl:order-first @3xl:col-start-3 @3xl:row-start-1 @3xl:grid @3xl:gap-0">
          <span className="flex items-center gap-2">
            <HealthLabel connection={connection} />
            {waiting ? (
              <Link
                to={`${href}?tab=unrouted`}
                className="relative text-xs font-medium whitespace-nowrap text-secondary-text hover:underline"
              >
                {t('unrouted.count', {
                  count: waiting,
                  formatted: formatNumber(waiting, i18n.language),
                })}
              </Link>
            ) : null}
          </span>
          <span className="truncate">{next ?? items}</span>
        </span>
        {last || connection.state !== 'draft' ? (
          <span
            className={cn(
              'whitespace-nowrap @3xl:col-start-4 @3xl:row-start-1 @3xl:text-right @3xl:text-sm @3xl:text-fg-muted',
              !last && '@max-3xl:hidden',
            )}
          >
            <span className="@3xl:sr-only">{t('meta.lastSuccess')} </span>
            {last ?? t('meta.never')}
          </span>
        ) : null}
      </div>
      <span className="sr-only">{sentence(connection)}</span>

      {problem ? (
        <ProblemNote problem={problem} className="relative col-span-full @3xl:ml-10" />
      ) : null}

      {manage ? (
        <ConnectionActions
          connection={connection}
          className="relative contents @3xl:col-start-5 @3xl:row-start-1 @3xl:flex @3xl:justify-self-end"
          primaryClassName="relative @max-3xl:order-last @max-3xl:col-span-full @max-3xl:ml-10 @max-3xl:justify-self-start"
          menuClassName="relative @max-3xl:col-start-2 @max-3xl:row-start-1 @max-3xl:justify-self-end"
        />
      ) : null}
    </li>
  )
}
