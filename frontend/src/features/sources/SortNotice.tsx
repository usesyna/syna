import { useQueries } from '@tanstack/react-query'
import { Split } from 'lucide-react'
import { useId } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { useMe } from '@/api/hooks'
import { useWorkspaceLabel } from '@/features/shell/workspaceLabel'
import { formatNumber } from '@/lib/format'
import { fetchConnections, sourceKeys, useInstanceConnections, useRoutingCounts } from './api'
import type { Connection } from './api'
import { canManage } from './access'
import { sourcePaths } from './paths'

/**
 * The sources with items waiting to be sorted, in a workspace or in all of them, each leading
 * to its "To sort" view. Only sources the person manages are named: the items themselves
 * are listed in the Inbox for whoever could file them.
 */
export function SortNotice({ workspaceId }: { workspaceId?: string }) {
  const { t, i18n } = useTranslation('sources')
  const titleId = useId()
  const me = useMe().data
  const label = useWorkspaceLabel()
  const counts = useRoutingCounts(true).data
  const rows = (counts?.items ?? []).filter(
    (row) => row.count > 0 && (!workspaceId || row.workspace_id === workspaceId),
  )
  // Items wait in the workspace they were routed to, while their source may live in another:
  // the sources are looked up in every workspace the person reads them in.
  const spaces = rows.length
    ? (me?.workspaces ?? [])
        .filter((workspace) => workspace.role !== 'guest')
        .map((workspace) => workspace.id)
    : []
  const lists = useQueries({
    queries: spaces.map((id) => ({
      queryKey: sourceKeys.list(id),
      queryFn: () => fetchConnections(id),
      staleTime: 30_000,
    })),
  })
  const instanceAdmin = Boolean(me?.user.is_instance_admin)
  const instance = useInstanceConnections(instanceAdmin && rows.length > 0)
  // Cached from before a demotion, the instance sources are no longer theirs to see.
  const instanceSources = instanceAdmin ? (instance.data ?? []) : []
  const known = new Map<string, Connection>()
  for (const connection of [...lists.flatMap((list) => list.data ?? []), ...instanceSources])
    if (instanceAdmin || connection.scope !== 'instance') known.set(connection.id, connection)
  const waiting = new Map<string, number>()
  for (const row of rows)
    if (known.has(row.connection_id))
      waiting.set(row.connection_id, (waiting.get(row.connection_id) ?? 0) + row.count)
  const workspaces = me?.workspaces ?? []
  const links = [...waiting].flatMap(([id, count]) => {
    const connection = known.get(id)!
    const workspace = workspaces.find((item) => item.id === connection.workspace_id)
    // The "To sort" view of a source is for those who manage it.
    const viewer = workspace && { role: workspace.role, kind: workspace.kind, userId: me?.user.id }
    return viewer && canManage(connection, viewer) ? [{ connection, workspace, count }] : []
  })
  if (!links.length) return null
  return (
    <section aria-labelledby={titleId} className="rounded-md border border-border px-3 py-2.5">
      <h2 id={titleId} className="flex items-center gap-2 text-xs font-semibold text-fg-muted">
        <Split aria-hidden className="size-4 text-secondary-text" />
        {t('toSort.title')}
      </h2>
      <ul className="mt-1.5 grid gap-0.5">
        {links.map(({ connection, workspace, count }) => (
          <li key={connection.id}>
            <Link
              to={sourcePaths.connection(workspace.slug, connection.id, undefined, 'unrouted')}
              className="flex items-baseline gap-2 rounded-sm px-1 py-1 text-sm hover:bg-subtle focus-visible:shadow-focus focus-visible:outline-none"
            >
              <span className="truncate font-medium">{connection.name}</span>
              {workspaceId ? null : (
                <span className="truncate text-xs text-fg-subtle">{label(workspace)}</span>
              )}
              <span className="ml-auto shrink-0 text-xs font-medium whitespace-nowrap text-secondary-text tabular-nums">
                {t('unrouted.count', { count, formatted: formatNumber(count, i18n.language) })}
              </span>
            </Link>
          </li>
        ))}
      </ul>
    </section>
  )
}
