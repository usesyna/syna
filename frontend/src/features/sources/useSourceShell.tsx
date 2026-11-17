import { Plug, Plus, RefreshCw } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { useNavigate } from 'react-router'
import { useMe } from '@/api/hooks'
import type { Workspace } from '@/api/hooks'
import type { PaletteCommand } from '@/features/shell/CommandPalette'
import type { SidebarSource } from '@/features/shell/Sidebar'
import { useConnections } from './api'
import type { Connection } from './api'
import { canManage, creatableScopes } from './access'
import { connectorLook } from './connectors'
import { abilities, healthKind, sortConnections } from './health'
import { sourcePaths } from './paths'
import { useConnectionOps } from './useOps'

const SIDEBAR_LIMIT = 6

function sidebarSync(connection: Connection): SidebarSource['sync'] | null {
  const kind = healthKind(connection)
  if (kind === 'stopped' || kind === 'failing') return { state: 'error' }
  if (kind === 'live' || kind === 'running') return { state: 'live' }
  const last = connection.health.last_success_at
  if (!last || kind === 'paused' || kind === 'draft' || kind === 'removing') return null
  return {
    state: 'synced',
    minutesAgo: Math.max(0, Math.round((Date.now() - new Date(last).getTime()) / 60_000)),
  }
}

/**
 * What the shell shows of the sources: the working ones in the sidebar, and
 * palette commands to connect, open and sync them.
 */
export function useSourceShell(workspace: Workspace | undefined, pathname: string) {
  const { t } = useTranslation('sources')
  const navigate = useNavigate()
  const userId = useMe().data?.user.id
  const connections = useConnections(workspace?.id).data ?? []
  const ops = useConnectionOps()
  if (!workspace) return { sources: [], commands: [], onAdd: undefined }

  const slug = workspace.slug
  const viewer = { role: workspace.role, kind: workspace.kind, userId }
  const canCreate = creatableScopes(workspace).length > 0
  const sorted = sortConnections(connections)

  const sources: SidebarSource[] = sorted.flatMap((connection) => {
    const sync = sidebarSync(connection)
    if (!sync) return []
    const href = sourcePaths.connection(slug, connection.id)
    return [
      {
        id: connection.id,
        name: connection.name,
        kind: connectorLook(connection.connector).hue,
        href,
        sync,
        current: pathname === href.split('?')[0],
      },
    ]
  })

  const group = t('palette.group')
  const commands: PaletteCommand[] = [
    ...(canCreate
      ? [
          {
            id: 'source-connect',
            label: t('palette.connect'),
            group,
            icon: <Plus aria-hidden />,
            keywords: ['connect', 'source', 'add', 'collega', 'fonte'],
            onSelect: () => void navigate(sourcePaths.catalogue(slug)),
          },
        ]
      : []),
    ...sorted.map((connection) => ({
      id: `source-open-${connection.id}`,
      label: t('palette.open', { name: connection.name }),
      group,
      icon: <Plug aria-hidden />,
      keywords: [connection.connector, connection.connector_name ?? ''],
      onSelect: () => void navigate(sourcePaths.connection(slug, connection.id)),
    })),
    ...sorted
      .filter((connection) => canManage(connection, viewer) && abilities(connection).sync)
      .map((connection) => ({
        id: `source-sync-${connection.id}`,
        label: t('palette.sync', { name: connection.name }),
        group,
        icon: <RefreshCw aria-hidden />,
        keywords: ['sync', 'sincronizza'],
        onSelect: () => ops.run(connection, 'sync'),
      })),
  ]

  return {
    sources: sources.slice(0, SIDEBAR_LIMIT),
    commands,
    onAdd: canCreate ? () => void navigate(sourcePaths.catalogue(slug)) : undefined,
  }
}
