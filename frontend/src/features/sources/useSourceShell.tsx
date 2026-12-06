import { Plug, Plus, RefreshCw } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { matchPath, useNavigate } from 'react-router'
import { useMe, useProjects } from '@/api/hooks'
import type { Workspace } from '@/api/hooks'
import type { PaletteCommand } from '@/features/shell/CommandPalette'
import type { PlaceEntry } from '@/features/sidebar/registry'
import { useConnections } from './api'
import { canManage, creatableScopes, targetProjects } from './access'
import { abilities, sortConnections } from './health'
import { sourcePaths } from './paths'
import { connectionPath, isFailing, sourcesTab, useWaitingIn } from './scope'
import { useConnectionOps } from './useOps'

/**
 * What the shell shows of the sources, which live in their projects: the
 * projects with a source that needs attention (a quiet dot on their row in the
 * sidebar), "Sources" for the palette's "Go to", and palette commands to
 * connect, open and sync them.
 */
export function useSourceShell(workspace: Workspace | undefined, pathname: string) {
  const { t } = useTranslation('sources')
  const navigate = useNavigate()
  const userId = useMe().data?.user.id
  const connections = useConnections(workspace?.id).data ?? []
  const projects = useProjects(workspace?.id).data ?? []
  const ops = useConnectionOps()
  const waiting = useWaitingIn(workspace ?? { id: '', role: 'guest' })
  if (!workspace) return { attention: new Set<string>(), commands: [], place: undefined }

  const slug = workspace.slug
  const viewer = { role: workspace.role, kind: workspace.kind, userId }
  const canCreate = creatableScopes(workspace).length > 0
  const sorted = sortConnections(connections)
  // A source that fails, or whose items wait to be sorted by the person.
  const attention = new Set(
    connections
      .filter((item) => isFailing(item) || waiting.has(item.id))
      .map((item) => item.project_id),
  )
  // Inside a project the person may import into, a new source starts there.
  const here = matchPath('/w/:workspace/p/:project/*', pathname)?.params.project
  const startIn = targetProjects(projects).find((project) => project.slug === here)?.slug

  const place: PlaceEntry | undefined = sourcesTab(workspace, connections, projects).shown
    ? {
        id: 'sources',
        label: t('title'),
        icon: <Plug aria-hidden />,
        href: sourcePaths.list(slug),
        keywords: ['sources', 'connections', 'connectors', 'fonti', 'connessioni'],
      }
    : undefined

  const group = t('palette.group')
  const commands: PaletteCommand[] = [
    ...(canCreate
      ? [
          {
            id: 'source-connect',
            label: t('palette.connect'),
            group,
            icon: <Plus aria-hidden />,
            keywords: ['connect', 'source', 'add', 'collega', 'fonte', 'aggiungi'],
            onSelect: () => void navigate(sourcePaths.catalogue(slug, startIn)),
          },
        ]
      : []),
    ...sorted.map((connection) => ({
      id: `source-open-${connection.id}`,
      label: t('palette.open', { name: connection.name }),
      group,
      icon: <Plug aria-hidden />,
      keywords: [connection.connector, connection.connector_name ?? ''],
      onSelect: () => void navigate(connectionPath(slug, connection, projects)),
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

  return { attention, commands, place }
}
