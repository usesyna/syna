import { useQueries } from '@tanstack/react-query'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { api, unwrap } from '@/api/client'
import { useProjects } from '@/api/hooks'
import type { Project, Workspace } from '@/api/hooks'
import { Skeleton } from '@/components/ui/Skeleton'
import { useWorkspaceDatabases } from '@/features/databases/api'
import { pageKeys } from '@/features/pages/api'
import { PageIcon } from '@/features/pages/PageIcon'
import { recentPageIds } from '@/features/pages/recent'
import { useDebouncedValue, useSuggestions } from '@/features/search/api'
import { whiteboardKeys } from '@/features/whiteboards/api'
import { BoardIcon } from '@/features/whiteboards/BoardIcon'
import { Choice, matches, PickerDialog } from './EmbedHost'

export type PickedKind = 'page' | 'database' | 'whiteboard'

export interface PickedTarget {
  kind: PickedKind
  id: string
}

interface Row extends PickedTarget {
  title: string
  icon: string | null
  projectId: string
}

const PER_GROUP = 6

/**
 * The picker of what a whiteboard shows as a card: a page, a database or a
 * whiteboard this person can open, found by its title. The same dialog and
 * choices as the pickers of blocks in pages; nothing is listed that the reader
 * could not open.
 */
export function TargetPicker({
  workspace,
  excludeId,
  onClose,
  onPick,
}: {
  workspace: Workspace
  /** The board the picker is opened from. */
  excludeId?: string
  onClose: () => void
  onPick: (target: PickedTarget) => void
}) {
  const { t } = useTranslation('embeds')
  const { t: tPages } = useTranslation('pages')
  const { t: tBoards } = useTranslation('whiteboards')
  const { t: tDb } = useTranslation('databases')
  const [query, setQuery] = useState('')
  const typed = useDebouncedValue(query.trim(), 120)
  const projects = useProjects(workspace.id)
  const databases = useWorkspaceDatabases(workspace.id)
  const boardLists = useQueries({
    queries: (projects.data ?? []).map((project: Project) => ({
      queryKey: whiteboardKeys.list(project.id),
      queryFn: () =>
        unwrap(
          api.GET('/api/v1/projects/{project_id}/whiteboards', {
            params: { path: { project_id: project.id } },
          }),
        ),
      staleTime: 30_000,
    })),
  })
  const recent = useQueries({
    queries: recentPageIds(workspace.id).map((id) => ({
      queryKey: pageKeys.page(id),
      queryFn: () =>
        unwrap(api.GET('/api/v1/pages/{page_id}', { params: { path: { page_id: id } } })),
      staleTime: 60_000,
      retry: false,
    })),
  })
  const found = useSuggestions({ q: typed, workspaceId: workspace.id, kinds: ['page'], limit: 12 })

  const databaseIds = new Set((databases.data ?? []).map((database) => database.id))
  const projectName = (id: string) => projects.data?.find((project) => project.id === id)?.name
  const allBoards: Row[] = boardLists
    .flatMap((list) => list.data ?? [])
    .sort((a, b) => b.updated_at.localeCompare(a.updated_at))
    .map((board) => ({
      kind: 'whiteboard',
      id: board.id,
      title: board.title,
      icon: board.icon,
      projectId: board.project_id,
    }))
  const allDatabases: Row[] = (databases.data ?? []).map((database) => ({
    kind: 'database',
    id: database.id,
    title: database.title,
    icon: database.icon,
    projectId: database.project_id,
  }))

  let pages: Row[]
  let shownDatabases: Row[]
  let boards: Row[]
  if (typed) {
    const suggested = found.data ?? []
    pages = suggested
      .filter((item) => item.page_id && !databaseIds.has(item.page_id))
      .map((item) => ({
        kind: 'page' as const,
        id: item.page_id!,
        title: item.title,
        icon: null,
        projectId: item.project_id,
      }))
    shownDatabases = allDatabases.filter((row) => matches(row.title || tDb('untitled'), typed))
    boards = allBoards.filter((row) => matches(row.title || tBoards('untitled'), typed))
  } else {
    pages = recent
      .map((result) => result.data)
      .filter((page) => page && !page.trashed_at && page.kind !== 'database')
      .map((page) => ({
        kind: 'page' as const,
        id: page!.id,
        title: page!.title,
        icon: page!.icon,
        projectId: page!.project_id,
      }))
    shownDatabases = allDatabases
    boards = allBoards
  }
  const groups = [
    { key: 'pages', label: typed ? t('cards.pages') : t('cards.recent'), rows: pages },
    { key: 'databases', label: t('cards.databases'), rows: shownDatabases },
    { key: 'whiteboards', label: t('cards.whiteboards'), rows: boards },
  ]
    .map((group) => ({
      ...group,
      rows: group.rows.filter((row) => row.id !== excludeId).slice(0, PER_GROUP * (typed ? 2 : 1)),
    }))
    .filter((group) => group.rows.length > 0)
  const loading =
    projects.isPending || databases.isPending || (Boolean(typed) && found.isPending && !found.data)

  const untitled = (kind: PickedKind) =>
    kind === 'whiteboard'
      ? tBoards('untitled')
      : kind === 'database'
        ? tDb('untitled')
        : tPages('untitled')

  return (
    <PickerDialog
      title={t('cards.pickerTitle')}
      lead={t('cards.pickerLead')}
      query={query}
      onQuery={setQuery}
      onClose={onClose}
    >
      {loading && groups.length === 0 ? (
        <Skeleton className="h-24" />
      ) : groups.length === 0 ? (
        <p className="px-2 py-6 text-center text-sm text-fg-subtle">
          {query ? t('picker.noMatch') : t('cards.nothing')}
        </p>
      ) : (
        groups.map((group) => (
          <section key={group.key} aria-label={group.label} className="mb-2">
            <h3 className="px-2 pt-1 pb-0.5 text-xs font-semibold text-fg-subtle">{group.label}</h3>
            {group.rows.map((row) => (
              <Choice
                key={row.id}
                icon={
                  row.kind === 'whiteboard' ? (
                    <BoardIcon icon={row.icon} />
                  ) : (
                    <PageIcon kind={row.kind === 'database' ? 'database' : 'doc'} icon={row.icon} />
                  )
                }
                label={row.title || untitled(row.kind)}
                hint={projectName(row.projectId)}
                onSelect={() => onPick({ kind: row.kind, id: row.id })}
              />
            ))}
          </section>
        ))
      )}
    </PickerDialog>
  )
}
