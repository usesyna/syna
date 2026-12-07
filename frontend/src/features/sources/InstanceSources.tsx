import { Plus } from 'lucide-react'
import { useContext, useMemo } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { isAdminRole, useWorkspaces } from '@/api/hooks'
import type { Workspace } from '@/api/hooks'
import { Button } from '@/components/ui/Button'
import { ShellPageContext } from '@/features/shell/WorkspaceContext'
import { useWorkspaceLabel } from '@/features/shell/workspaceLabel'
import { formatNumber } from '@/lib/format'
import { useRoutingCounts, useRoutingRules } from './api'
import type { Connection } from './api'
import { sortConnections } from './health'
import { ConnectorGlyph, HealthLabel, When, useConnectorName, useNow } from './parts'
import { sourcePaths } from './paths'
import { waitingByConnection } from './scope'

/**
 * The workspace a new instance source falls back to, to start with: the one open, when the
 * person administers it, else the first shared workspace they administer.
 */
export function useInstanceFallback(): Workspace | undefined {
  const current = useContext(ShellPageContext)?.workspace
  const workspaces = useWorkspaces()
  const fits = (workspace: Workspace | undefined) =>
    workspace?.kind === 'company' && isAdminRole(workspace.role)
  return fits(current) ? current : workspaces.find(fits)
}

/** Opens the catalogue with "Whole instance" chosen, in a workspace the person administers. */
export function ConnectInstanceSource({ variant }: { variant?: 'primary' }) {
  const { t } = useTranslation('sources')
  const fallback = useInstanceFallback()
  if (!fallback) return null
  return (
    <Button asChild size="sm" variant={variant}>
      <Link to={`${sourcePaths.catalogue(fallback.slug)}?scope=instance`}>
        <Plus aria-hidden />
        {t('home.connect')}
      </Link>
    </Button>
  )
}

/**
 * The sources of the whole instance, for instance admins: for each its state, where what no
 * rule takes falls back, its rules, its last import and what waits to be sorted.
 */
export function InstanceSourceList({ connections }: { connections: Connection[] }) {
  const counts = useRoutingCounts(true).data
  const waiting = useMemo(() => waitingByConnection(counts), [counts])
  const workspaces = useWorkspaces()
  const current = useContext(ShellPageContext)?.workspace
  // Instance admins manage an instance source from any workspace: outside its fallback one it
  // opens in the workspace open, or else the first they belong to.
  const host = [current, ...workspaces].find((workspace) => workspace && workspace.role !== 'guest')
  const now = useNow()
  return (
    <ul className="divide-y divide-border rounded-md border border-border bg-surface">
      {sortConnections(connections).map((connection) => (
        <InstanceSourceRow
          key={connection.id}
          connection={connection}
          workspace={workspaces.find((workspace) => workspace.id === connection.workspace_id)}
          host={host}
          waiting={waiting.get(connection.id) ?? 0}
          now={now}
        />
      ))}
    </ul>
  )
}

function InstanceSourceRow({
  connection,
  workspace,
  host,
  waiting,
  now,
}: {
  connection: Connection
  /** The fallback workspace, when the person is a member of it. */
  workspace: Workspace | undefined
  /** A workspace of the person's to open the source in, without the fallback one. */
  host: Workspace | undefined
  waiting: number
  now: number
}) {
  const { t, i18n } = useTranslation('sources')
  const connectorName = useConnectorName()
  const label = useWorkspaceLabel()
  const draft = connection.state === 'draft'
  const rules = useRoutingRules(connection.id, !draft)
  // A draft is resumed in its fallback workspace, where its setup chooses projects.
  const href = workspace
    ? draft
      ? sourcePaths.draft(workspace.slug, connection.connector, connection.id)
      : sourcePaths.connection(workspace.slug, connection.id)
    : host && !draft
      ? sourcePaths.connection(host.slug, connection.id)
      : undefined
  const last = connection.health.last_success_at
  const meta = [
    connectorName(connection.connector, connection.connector_name),
    workspace
      ? t('instance.fallback', { workspace: label(workspace) })
      : t('instance.fallbackHidden'),
    rules.data ? t('instance.rules', { count: rules.data.length }) : null,
  ].filter(Boolean)
  return (
    <li className="relative flex flex-wrap items-center gap-x-4 gap-y-2 px-4 py-3 hover:bg-subtle has-[a:focus-visible]:bg-subtle">
      <div className="flex min-w-0 flex-1 basis-64 items-center gap-3">
        <ConnectorGlyph connector={connection.connector} />
        <div className="grid min-w-0 gap-0.5">
          {href ? (
            <Link
              to={href}
              className="truncate font-medium outline-none after:absolute after:inset-0 after:content-['']"
            >
              {connection.name}
            </Link>
          ) : (
            <span className="truncate font-medium">{connection.name}</span>
          )}
          <span className="truncate text-xs text-fg-muted">{meta.join(' · ')}</span>
        </div>
      </div>
      <div className="flex flex-wrap items-center gap-x-4 gap-y-1 pl-11 text-xs text-fg-subtle tabular-nums sm:pl-0">
        <HealthLabel connection={connection} />
        {draft ? null : (
          <span>
            {last ? (
              <>
                {t('instance.lastImport')} <When value={last} now={now} />
              </>
            ) : (
              t('instance.noImport')
            )}
          </span>
        )}
        {waiting && href ? (
          <Link
            to={`${href}?tab=unrouted`}
            className="relative font-medium whitespace-nowrap text-secondary-text hover:underline"
          >
            {t('unrouted.count', {
              count: waiting,
              formatted: formatNumber(waiting, i18n.language),
            })}
          </Link>
        ) : waiting ? (
          <span className="font-medium text-secondary-text">
            {t('unrouted.count', {
              count: waiting,
              formatted: formatNumber(waiting, i18n.language),
            })}
          </span>
        ) : null}
      </div>
    </li>
  )
}
