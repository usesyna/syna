import { useInfiniteQuery } from '@tanstack/react-query'
import { Archive, CircleCheck, Pencil, Plus, TriangleAlert } from 'lucide-react'
import { useContext, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { api, unwrap } from '@/api/client'
import type { Schemas } from '@/api/client'
import { mayDo, useMe, useProjectNames } from '@/api/hooks'
import { ListLoading } from '@/components/ListLoading'
import { LoadError } from '@/components/LoadError'
import { Button } from '@/components/ui/Button'
import { EmptyState } from '@/components/ui/EmptyState'
import { SearchField, Select } from '@/components/ui/Input'
import { SegmentedControl } from '@/components/ui/SegmentedControl'
import {
  ShellPageContext,
  useCurrentWorkspace,
  usePageTitle,
} from '@/features/shell/WorkspaceContext'
import { WhoMay } from '@/features/settings/WhoMay'
import { useWorkspaceLabel } from '@/features/shell/workspaceLabel'
import { useRecordProgress } from '@/features/home/progress'
import { CreateProjectDialog } from './CreateProjectDialog'
import { ProjectDirectoryTable } from './ProjectDirectoryTable'
import type { Column, DirectoryRow } from './ProjectDirectoryTable'

const filterOptions = [
  ['review', CircleCheck],
  ['attention', TriangleAlert],
  ['writable', Pencil],
  ['archived', Archive],
] as const
const noFilters = { review: false, attention: false, writable: false, archived: false }

export function AllProjectsPage() {
  const workspace = useCurrentWorkspace()
  const all = useContext(ShellPageContext)?.allWorkspaces
  return <ProjectDirectory key={all ? 'all' : workspace.id} all={Boolean(all)} />
}

function ProjectDirectory({ all }: { all: boolean }) {
  const { t } = useTranslation(['projects', 'memories'])
  const workspace = useCurrentWorkspace()
  const shell = useContext(ShellPageContext)
  const me = useMe().data!
  const label = useWorkspaceLabel()
  const [search, setSearch] = useState('')
  const [workspaceFilter, setWorkspaceFilter] = useState('')
  const [view, setView] = useState<'workspace' | 'flat'>('workspace')
  const [filters, setFilters] = useState(noFilters)
  const [creating, setCreating] = useState(false)
  const [sort, setSort] = useState<{ column: Column; descending: boolean }>({
    column: 'project',
    descending: false,
  })
  const term = search.trim().toLocaleLowerCase()
  const personal = me.workspaces.find((w) => w.kind === 'personal')
  const params = {
    sort: view === 'flat' ? sort.column : ('workspace' as const),
    descending: view === 'flat' && sort.descending,
    match_default: Boolean(term && t('defaultName').toLocaleLowerCase().includes(term)),
    match_workspace:
      personal && term && label(personal).toLocaleLowerCase().includes(term)
        ? personal.id
        : undefined,
    workspace_id: all ? workspaceFilter || undefined : workspace.id,
    search,
    ...filters,
  }
  const names = useProjectNames<Schemas['DirectoryProject']>()
  const query = useInfiniteQuery({
    queryKey: ['project-directory', me.user.id, params],
    initialPageParam: 0,
    getNextPageParam: (page: Schemas['DirectoryProject'][], _, offset) =>
      page.length === 50 ? offset + 50 : undefined,
    queryFn: ({ signal, pageParam }) =>
      unwrap(
        api.GET('/api/v1/me/projects', {
          params: { query: { ...params, offset: pageParam, limit: 50 } },
          signal,
        }),
      ),
    gcTime: 0,
  })
  usePageTitle(t('all.title'))

  const spaces = all ? me.workspaces.filter((w) => w.role !== 'guest') : [workspace]
  // Browsing counts once the directory has loaded, for the workspaces it listed.
  useRecordProgress(
    all ? (workspaceFilter ? [workspaceFilter] : spaces.map((w) => w.id)) : workspace.id,
    'browsed',
    query.isSuccess,
  )
  const byId = new Map(spaces.map((w) => [w.id, w]))
  const rows: DirectoryRow[] = names(query.data?.pages.flat() ?? []).flatMap((p) => {
    const ws = byId.get(p.workspace_id)
    return ws ? [{ ...p, workspace: ws, workspaceName: label(ws) }] : []
  })
  const asked = all ? byId.get(workspaceFilter) : workspace
  const canCreate = spaces.some((w) => mayDo(w, 'create_projects'))
  const lead = all
    ? t('directory.leadAll', { count: spaces.length })
    : t('directory.leadSolo', { name: label(workspace) })
  const controls = (
    <div className="flex flex-wrap items-center gap-2.5">
      <SearchField
        value={search}
        onValueChange={setSearch}
        label={t('directory.search')}
        placeholder={t('directory.search')}
        className="w-full sm:w-70 narrow:min-w-0 narrow:flex-1 narrow:basis-60"
      />
      <SegmentedControl
        label={t('directory.group')}
        value={view}
        onValueChange={setView}
        options={[
          { value: 'workspace', label: t('directory.grouped') },
          { value: 'flat', label: t('directory.flat') },
        ]}
      />
      {canCreate && (
        <Button
          size="sm"
          className="ml-auto"
          onClick={() => (all ? shell?.requestCreate?.('project') : setCreating(true))}
        >
          <Plus aria-hidden />
          {t('all.create')}
        </Button>
      )}
      {asked ? <WhoMay workspace={asked} action="create_projects" /> : null}
      <div className="flex w-full flex-wrap items-center gap-1.5">
        {filterOptions.map(([key, Icon]) => (
          <Button
            key={key}
            size="xs"
            variant={filters[key] ? 'ghost' : 'secondary'}
            aria-pressed={filters[key]}
            onClick={() => setFilters((prev) => ({ ...prev, [key]: !prev[key] }))}
          >
            <Icon aria-hidden className="size-3" />
            {t(`directory.filters.${key}`)}
          </Button>
        ))}
        {all && spaces.length > 1 && (
          <Select
            aria-label={t('directory.workspaceFilter')}
            value={workspaceFilter}
            onChange={(e) => setWorkspaceFilter(e.target.value)}
            className="max-w-full [&_select]:h-(--control-xs) [&_select]:text-xs"
          >
            <option value="">{t('directory.allSpaces')}</option>
            {spaces.map((w) => (
              <option key={w.id} value={w.id}>
                {label(w)}
              </option>
            ))}
          </Select>
        )}
      </div>
    </div>
  )
  const content = query.isError ? (
    <LoadError error={query.error} onRetry={query.refetch} />
  ) : query.isPending ? (
    <ListLoading rows={4} />
  ) : !rows.length && !search && !workspaceFilter && !Object.values(filters).some(Boolean) ? (
    <EmptyState
      title={t('all.emptyTitle')}
      description={t(canCreate ? 'all.emptyBody' : 'all.emptyBodyMember')}
    />
  ) : !rows.length ? (
    <EmptyState
      title={t('directory.noMatch')}
      description={t('directory.noMatchBody')}
      actions={
        <Button
          size="sm"
          onClick={() => {
            setSearch('')
            setWorkspaceFilter('')
            setFilters(noFilters)
          }}
        >
          {t('directory.clear')}
        </Button>
      }
    />
  ) : (
    <div className="overflow-x-auto">
      <ProjectDirectoryTable
        rows={rows}
        sort={sort}
        setSort={setSort}
        flat={view === 'flat'}
        selectWorkspace={all ? shell?.selectWorkspace : undefined}
      />
      {query.hasNextPage && (
        <Button disabled={query.isFetchingNextPage} onClick={() => void query.fetchNextPage()}>
          {t('memories:list.loadMore')}
        </Button>
      )}
    </div>
  )
  // The title and the tabs are those of the frame above, in every mode.
  return (
    <div className="space-y-4 px-4 pt-4 pb-16 sm:px-8">
      <p className="text-sm text-fg-muted">{lead}</p>
      {controls}
      {content}
      {creating && (
        <CreateProjectDialog
          workspace={workspace}
          workspaceLabel={label(workspace)}
          open
          onOpenChange={setCreating}
        />
      )}
    </div>
  )
}
