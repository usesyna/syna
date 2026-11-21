import { useQuery } from '@tanstack/react-query'
import { CircleCheck, Pencil, Plus, TriangleAlert } from 'lucide-react'
import { useContext, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { api, unwrap } from '@/api/client'
import type { Schemas } from '@/api/client'
import { isAdminRole, useMe, useProjectNames } from '@/api/hooks'
import { ListLoading } from '@/components/ListLoading'
import { LoadError } from '@/components/LoadError'
import { Page } from '@/components/Page'
import { Button } from '@/components/ui/Button'
import { EmptyState } from '@/components/ui/EmptyState'
import { SearchField, Select } from '@/components/ui/Input'
import { SegmentedControl } from '@/components/ui/SegmentedControl'
import { canEditIn } from '@/features/pages/roles'
import {
  ShellPageContext,
  useCurrentWorkspace,
  usePageTitle,
} from '@/features/shell/WorkspaceContext'
import { useWorkspaceLabel } from '@/features/shell/workspaceLabel'
import { CreateProjectDialog } from './CreateProjectDialog'
import { ProjectDirectoryTable } from './ProjectDirectoryTable'
import type { DirectoryRow } from './ProjectDirectoryTable'

const filterOptions = [
  ['review', CircleCheck],
  ['attention', TriangleAlert],
  ['writable', Pencil],
] as const
const noFilters = { review: false, attention: false, writable: false }

export function AllProjectsPage() {
  const workspace = useCurrentWorkspace()
  const all = useContext(ShellPageContext)?.allWorkspaces
  return <ProjectDirectory key={all ? 'all' : workspace.id} all={Boolean(all)} />
}

function ProjectDirectory({ all }: { all: boolean }) {
  const { t, i18n } = useTranslation('projects')
  const workspace = useCurrentWorkspace()
  const shell = useContext(ShellPageContext)
  const me = useMe().data!
  const label = useWorkspaceLabel()
  const workspaceId = all ? undefined : workspace.id
  const query = useQuery({
    queryKey: ['project-directory', me.user.id, workspaceId ?? 'all'],
    queryFn: () =>
      unwrap(api.GET('/api/v1/me/projects', { params: { query: { workspace_id: workspaceId } } })),
    select: useProjectNames<Schemas['DirectoryProject']>(),
    gcTime: 0,
  })
  const [search, setSearch] = useState('')
  const [workspaceFilter, setWorkspaceFilter] = useState('')
  const [view, setView] = useState<'workspace' | 'flat'>('workspace')
  const [filters, setFilters] = useState(noFilters)
  const [creating, setCreating] = useState(false)
  usePageTitle(t('all.title'))

  const spaces = all ? me.workspaces.filter((w) => w.role !== 'guest') : [workspace]
  const byId = new Map(spaces.map((w) => [w.id, w]))
  const rows: DirectoryRow[] = (query.isSuccess ? query.data : []).flatMap((p) => {
    const ws = byId.get(p.workspace_id)
    return ws ? [{ ...p, workspace: ws, workspaceName: label(ws) }] : []
  })
  const represented = new Set(rows.map((p) => p.workspace.id))
  const term = search.trim().toLocaleLowerCase(i18n.language)
  const filtered = rows.filter(
    (p) =>
      (!workspaceFilter || p.workspace_id === workspaceFilter) &&
      (!filters.review || p.review_count > 0) &&
      (!filters.attention || p.sources_need_attention) &&
      (!filters.writable || canEditIn(p)) &&
      (!term ||
        [p.name, p.workspaceName].some((name) =>
          name.toLocaleLowerCase(i18n.language).includes(term),
        )),
  )
  const canCreate = spaces.some((w) => isAdminRole(w.role))
  const lead = all
    ? t('directory.leadAll', { count: represented.size })
    : t('directory.leadSolo', { name: label(workspace) })
  const controls = (
    <div className="flex flex-wrap items-center gap-2.5">
      <SearchField
        value={search}
        onValueChange={setSearch}
        label={t('directory.search')}
        placeholder={t('directory.search')}
        className="w-full sm:w-70"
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
        {all && represented.size > 1 && (
          <Select
            aria-label={t('directory.workspaceFilter')}
            value={workspaceFilter}
            onChange={(e) => setWorkspaceFilter(e.target.value)}
            className="max-w-full [&_select]:h-(--control-xs) [&_select]:text-xs"
          >
            <option value="">{t('directory.allSpaces')}</option>
            {spaces
              .filter((w) => represented.has(w.id))
              .map((w) => (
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
  ) : !rows.length ? (
    <EmptyState
      title={t('all.emptyTitle')}
      description={t(canCreate ? 'all.emptyBody' : 'all.emptyBodyMember')}
    />
  ) : !filtered.length ? (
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
        rows={filtered}
        flat={view === 'flat'}
        selectWorkspace={all ? shell?.selectWorkspace : undefined}
      />
    </div>
  )
  if (all)
    return (
      <Page
        title={t('all.title')}
        lead={query.isSuccess ? lead : undefined}
        below={controls}
        className="max-w-260 sm:px-12 [&>div]:mt-4"
      >
        {content}
      </Page>
    )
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
