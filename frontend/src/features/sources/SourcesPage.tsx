import { Plus } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { Link, useNavigate } from 'react-router'
import { isAdminRole, useLevels, useMe, useProjects } from '@/api/hooks'
import type { Level, Project } from '@/api/hooks'
import { LoadError } from '@/components/LoadError'
import { Page } from '@/components/Page'
import { Button } from '@/components/ui/Button'
import { Skeleton } from '@/components/ui/Skeleton'
import { Tooltip } from '@/components/ui/Tooltip'
import { useShortcuts } from '@/features/memories/keys'
import { useCurrentWorkspace, usePageTitle } from '@/features/shell/WorkspaceContext'
import { formatNumber } from '@/lib/format'
import { useConnections, useOverview } from './api'
import type { Connection, Overview } from './api'
import { canManage, creatableScopes } from './access'
import { Catalogue } from './CatalogPage'
import { ConnectionActions } from './ConnectionActions'
import { sortConnections } from './health'
import {
  ConnectorGlyph,
  HealthLabel,
  ProblemNote,
  TargetLine,
  When,
  useConnectorName,
  useHealthSentence,
  useNow,
} from './parts'
import { sourcePaths } from './paths'

export function SourcesPage() {
  const { t } = useTranslation('sources')
  const workspace = useCurrentWorkspace()
  const navigate = useNavigate()
  const connections = useConnections(workspace.id)
  const isAdmin = workspace.kind === 'company' && isAdminRole(workspace.role)
  const overview = useOverview(workspace.id, isAdmin)
  const canCreate = creatableScopes(workspace).length > 0
  usePageTitle(t('title'))
  useShortcuts({ c: () => void navigate(sourcePaths.catalogue(workspace.slug)) }, canCreate)

  const list = connections.data ?? []
  const empty = connections.isSuccess && list.length === 0

  return (
    <Page
      title={t('title')}
      lead={empty ? undefined : t('lead')}
      actions={
        canCreate && !empty ? (
          <Tooltip content={t('home.connect')} shortcut="c">
            <Button asChild variant="primary">
              <Link to={sourcePaths.catalogue(workspace.slug)}>
                <Plus aria-hidden />
                {t('home.connect')}
              </Link>
            </Button>
          </Tooltip>
        ) : undefined
      }
    >
      {connections.isPending ? (
        <RowsLoading />
      ) : connections.isError ? (
        <LoadError error={connections.error} onRetry={connections.refetch} className="p-0 sm:p-0" />
      ) : empty ? (
        <EmptySources canCreate={canCreate} />
      ) : (
        <>
          {isAdmin && overview.data ? <AdminOverview overview={overview.data} /> : null}
          <ConnectionGroups connections={list} />
        </>
      )}
    </Page>
  )
}

function RowsLoading() {
  const { t } = useTranslation()
  return (
    <div aria-busy className="border-t border-border">
      <span className="sr-only">{t('ui.loading')}</span>
      {[0, 1, 2].map((index) => (
        <div key={index} className="flex gap-3 border-b border-border py-4">
          <Skeleton className="size-8 rounded-sm" />
          <div className="grid flex-1 gap-2.5 pt-1">
            <Skeleton className="w-1/3" />
            <Skeleton className="w-2/3" />
          </div>
        </div>
      ))}
    </div>
  )
}

/** No connection yet: what a source is, and the catalogue right there. */
function EmptySources({ canCreate }: { canCreate: boolean }) {
  const { t } = useTranslation('sources')
  return (
    <div className="grid gap-8">
      <div className="max-w-(--measure)">
        <h2 className="font-display text-xl font-semibold tracking-heading">{t('empty.title')}</h2>
        <p className="mt-1 text-fg-muted">{t('empty.body')}</p>
        {canCreate ? null : <p className="mt-3 text-sm text-fg-subtle">{t('empty.askAdmin')}</p>}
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
    <section aria-label={t('overview.label')} className="mb-8">
      <dl className="grid grid-cols-2 gap-px overflow-hidden rounded-md border border-border bg-border sm:grid-cols-4">
        {stats.map((stat) => (
          <div key={stat.label} className="bg-surface px-4 py-3">
            <dt className="text-xs font-semibold text-fg-subtle">{stat.label}</dt>
            <dd
              className={
                stat.alert
                  ? 'mt-0.5 font-display text-2xl font-semibold text-danger-text tabular-nums'
                  : 'mt-0.5 font-display text-2xl font-semibold tabular-nums'
              }
            >
              {formatNumber(stat.value, i18n.language)}
            </dd>
          </div>
        ))}
      </dl>
      <p className="mt-2 text-xs text-fg-subtle">{t('overview.personalNote')}</p>
    </section>
  )
}

function ConnectionGroups({ connections }: { connections: Connection[] }) {
  const { t } = useTranslation('sources')
  const workspace = useCurrentWorkspace()
  const userId = useMe().data?.user.id
  const projects = useProjects(workspace.id).data ?? []
  const levels = useLevels(workspace.id).data ?? []
  const now = useNow()
  const viewer = { role: workspace.role, kind: workspace.kind, userId }
  const rows = (items: Connection[]) => (
    <ul className="border-t border-border">
      {sortConnections(items).map((connection) => (
        <ConnectionRow
          key={connection.id}
          connection={connection}
          projects={projects}
          levels={levels}
          now={now}
          manage={canManage(connection, viewer)}
        />
      ))}
    </ul>
  )
  if (workspace.kind === 'personal') return rows(connections)
  const shared = connections.filter((connection) => connection.scope === 'shared')
  const personal = connections.filter((connection) => connection.scope === 'personal')
  return (
    <div className="grid gap-10">
      {shared.length > 0 ? (
        <section aria-labelledby="sources-shared">
          <GroupHead id="sources-shared" title={t('groups.shared')} help={t('groups.sharedHelp')} />
          {rows(shared)}
        </section>
      ) : null}
      {personal.length > 0 ? (
        <section aria-labelledby="sources-personal">
          <GroupHead
            id="sources-personal"
            title={t('groups.personal')}
            help={t('groups.personalHelp')}
          />
          {rows(personal)}
        </section>
      ) : null}
    </div>
  )
}

function GroupHead({ id, title, help }: { id: string; title: string; help: string }) {
  return (
    <div className="mb-2 flex flex-wrap items-baseline gap-x-3">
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
}

function ConnectionRow({ connection, projects, levels, now, manage }: ConnectionRowProps) {
  const { t, i18n } = useTranslation('sources')
  const workspace = useCurrentWorkspace()
  const connectorName = useConnectorName()
  const sentence = useHealthSentence()
  const { health } = connection
  const href =
    connection.state === 'draft' && manage
      ? sourcePaths.draft(workspace.slug, connection.connector, connection.id)
      : sourcePaths.connection(workspace.slug, connection.id)
  return (
    <li className="group/row relative flex items-start gap-3 border-b border-border py-4 transition-colors duration-(--duration-fast) ease-out hover:bg-subtle/60 sm:px-2">
      <ConnectorGlyph connector={connection.connector} className="mt-0.5" />
      <div className="grid min-w-0 flex-1 gap-1">
        <div className="flex min-w-0 flex-wrap items-baseline gap-x-2">
          <Link
            to={href}
            className="truncate font-semibold text-fg outline-none after:absolute after:inset-0 after:content-[''] focus-visible:underline"
          >
            {connection.name}
          </Link>
          <span className="text-sm text-fg-subtle">
            {connectorName(connection.connector, connection.connector_name)}
          </span>
        </div>
        <div className="flex min-w-0 flex-wrap items-center gap-x-3 gap-y-1 text-sm text-fg-muted">
          <TargetLine connection={connection} projects={projects} levels={levels} />
        </div>
        <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-fg-subtle tabular-nums">
          <HealthLabel connection={connection} />
          <span className="sr-only">{sentence(connection)}</span>
          {health.last_success_at ? (
            <span>
              {t('meta.lastSuccess')} <When value={health.last_success_at} now={now} />
            </span>
          ) : null}
          {health.next_sync_at && connection.state === 'active' && !health.running ? (
            <span>
              {t('meta.nextRun')} <When value={health.next_sync_at} now={now} />
            </span>
          ) : null}
          {connection.state !== 'draft' ? (
            <span>
              {t('meta.items', {
                count: health.item_count,
                formatted: formatNumber(health.item_count, i18n.language),
              })}
            </span>
          ) : null}
        </div>
        {health.problem && connection.state !== 'draft' ? (
          <ProblemNote problem={health.problem} className="relative mt-1.5" />
        ) : null}
      </div>
      {manage ? (
        <div className="relative shrink-0">
          <ConnectionActions connection={connection} />
        </div>
      ) : null}
    </li>
  )
}
