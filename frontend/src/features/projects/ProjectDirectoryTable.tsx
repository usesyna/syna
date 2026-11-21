import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import type { Schemas } from '@/api/client'
import type { Workspace } from '@/api/hooks'
import { Button } from '@/components/ui/Button'
import { Table, TableCell, TableHead, TableRow } from '@/components/ui/Table'
import { WorkspaceMark } from '@/features/home/WorkspaceMark'
import { formatDateTime, formatRelative } from '@/lib/format'
import { paths } from '@/lib/paths'

export type DirectoryRow = Schemas['DirectoryProject'] & {
  workspace: Workspace
  workspaceName: string
}
type Column = 'project' | 'workspace' | 'role' | 'review' | 'sources' | 'updated'

const columns: Column[] = ['project', 'workspace', 'role', 'review', 'sources', 'updated']
const desktop = 'hidden md:table-cell'
const linkClass =
  'rounded-xs text-secondary-text hover:underline focus-visible:shadow-focus focus-visible:outline-none'

export function ProjectDirectoryTable({
  rows,
  flat,
  selectWorkspace,
}: {
  rows: DirectoryRow[]
  flat: boolean
  selectWorkspace?: (id: string) => void
}) {
  const { t, i18n } = useTranslation('projects')
  const { t: common } = useTranslation()
  const [sort, setSort] = useState<{ column: Column; descending: boolean }>({
    column: 'project',
    descending: false,
  })
  const collator = new Intl.Collator(i18n.language, { numeric: true, sensitivity: 'base' })
  function compare(a: DirectoryRow, b: DirectoryRow) {
    switch (sort.column) {
      case 'project':
        return collator.compare(a.name, b.name)
      case 'workspace':
        return collator.compare(a.workspaceName, b.workspaceName)
      case 'role':
        return collator.compare(common(`roles.${a.role}`), common(`roles.${b.role}`))
      case 'review':
        return a.review_count - b.review_count
      case 'sources':
        return Number(a.sources_need_attention) - Number(b.sources_need_attention)
      case 'updated':
        return Date.parse(a.updated_at) - Date.parse(b.updated_at)
    }
  }
  const ordered = [...rows].sort(
    (a, b) =>
      (flat
        ? compare(a, b) * (sort.descending ? -1 : 1)
        : collator.compare(a.workspaceName, b.workspaceName)) ||
      collator.compare(a.name, b.name) ||
      collator.compare(a.workspaceName, b.workspaceName) ||
      a.id.localeCompare(b.id),
  )
  const groups = new Map<string, DirectoryRow[]>()
  for (const row of ordered) {
    const key = flat ? 'all' : row.workspace.id
    const group = groups.get(key)
    if (group) group.push(row)
    else groups.set(key, [row])
  }
  const visibleColumns = columns.filter((column) => flat || column !== 'workspace')
  return (
    <Table aria-label={t('all.title')}>
      <thead>
        <tr>
          {visibleColumns.map((column) => (
            <TableHead
              key={column}
              numeric={column === 'review' || column === 'updated'}
              className={column === 'project' || column === 'review' ? undefined : desktop}
              sort={
                flat && sort.column === column
                  ? sort.descending
                    ? 'descending'
                    : 'ascending'
                  : undefined
              }
            >
              {flat ? (
                <button
                  className="cursor-pointer rounded-xs hover:text-fg focus-visible:shadow-focus focus-visible:outline-none"
                  onClick={() =>
                    setSort({
                      column,
                      descending:
                        sort.column === column
                          ? !sort.descending
                          : column === 'updated' || column === 'review' || column === 'sources',
                    })
                  }
                >
                  {t(`directory.columns.${column}`)}
                </button>
              ) : (
                t(`directory.columns.${column}`)
              )}
            </TableHead>
          ))}
        </tr>
      </thead>
      {Array.from(groups, ([key, projects]) => {
        const { workspace, workspaceName } = projects[0]!
        return (
          <tbody key={key} className="group/workspace">
            {!flat && (
              <tr>
                <th
                  scope="rowgroup"
                  colSpan={visibleColumns.length}
                  className="border-b border-border px-2 pt-3 pb-1.5 text-left"
                >
                  <div className="flex min-w-0 items-center gap-2">
                    <WorkspaceMark workspace={workspace} />
                    <span className="min-w-0 truncate font-display font-semibold">
                      {workspaceName}
                    </span>
                    <span className="hidden text-xs font-normal text-fg-subtle sm:inline">
                      {workspace.kind !== 'personal' && common(`roles.${workspace.role}`) + ' · '}
                      {t('directory.count', { count: projects.length })}
                    </span>
                    {selectWorkspace && (
                      <Button
                        size="xs"
                        variant="ghost"
                        className="ml-auto sm:opacity-0 sm:group-hover/workspace:opacity-100 sm:focus-visible:opacity-100"
                        onClick={() => selectWorkspace(workspace.id)}
                      >
                        {t('directory.only', { name: workspaceName })}
                      </Button>
                    )}
                  </div>
                </th>
              </tr>
            )}
            {projects.map((p) => (
              <TableRow key={p.id} className="relative focus-within:bg-subtle">
                <TableCell className="max-w-52">
                  <Link
                    to={paths.project(p.workspace.slug, p.slug)}
                    className="flex items-center gap-2 font-semibold after:absolute after:inset-0 focus-visible:shadow-focus focus-visible:outline-none"
                  >
                    <WorkspaceMark workspace={p.workspace} />
                    <span className="min-w-0">
                      <span className="block truncate">{p.name}</span>
                      {flat && (
                        <span className="block truncate text-xs font-normal text-fg-muted md:hidden">
                          {p.workspaceName}
                        </span>
                      )}
                    </span>
                  </Link>
                </TableCell>
                {flat && (
                  <TableCell className={desktop + ' max-w-36 truncate text-fg-muted'}>
                    {p.workspaceName}
                  </TableCell>
                )}
                <TableCell className={desktop + ' text-fg-muted'}>
                  {p.workspace.kind === 'personal' ? '–' : common(`roles.${p.role}`)}
                </TableCell>
                <TableCell variant="num">
                  {p.review_count > 0 ? (
                    <Link
                      to={paths.projectTab(p.workspace.slug, p.slug, 'review')}
                      className={linkClass + ' relative text-xs font-semibold'}
                    >
                      {t('all.toReview', { count: p.review_count })}
                    </Link>
                  ) : (
                    '–'
                  )}
                </TableCell>
                <TableCell className={desktop}>
                  {p.sources_need_attention ? (
                    <Link
                      to={paths.projectTab(p.workspace.slug, p.slug, 'sources')}
                      className={
                        linkClass +
                        ' relative inline-flex items-center gap-1.5 text-xs font-semibold text-warning-text'
                      }
                    >
                      <span aria-hidden className="size-1.5 rounded-full bg-warning" />
                      {t('directory.attention')}
                    </Link>
                  ) : (
                    <span className="text-fg-subtle">{t('directory.healthy')}</span>
                  )}
                </TableCell>
                <TableCell className={desktop + ' text-right'} variant="date">
                  <time dateTime={p.updated_at} title={formatDateTime(p.updated_at, i18n.language)}>
                    {formatRelative(p.updated_at, i18n.language)}
                  </time>
                </TableCell>
              </TableRow>
            ))}
          </tbody>
        )
      })}
    </Table>
  )
}
