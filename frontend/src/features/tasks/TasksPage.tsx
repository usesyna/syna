import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { CheckCircle2, ChevronDown, Database } from 'lucide-react'
import { useContext, useEffect, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { usePagedFeed } from '@/api/usePagedFeed'
import { errorMessage } from '@/api/errors'
import { useMe } from '@/api/hooks'
import type { Schemas } from '@/api/client'
import { ListLoading } from '@/components/ListLoading'
import { LoadError } from '@/components/LoadError'
import { Page } from '@/components/Page'
import { Count } from '@/components/ui/Badge'
import { Button } from '@/components/ui/Button'
import { Checkbox } from '@/components/ui/Checkbox'
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuRadioGroup,
  DropdownMenuRadioItem,
  DropdownMenuTrigger,
} from '@/components/ui/DropdownMenu'
import { Select } from '@/components/ui/Input'
import { Kbd } from '@/components/ui/Kbd'
import { SegmentedControl } from '@/components/ui/SegmentedControl'
import { OptionPill } from '@/features/databases/components/look'
import type { OptionColor } from '@/features/databases/model/types'
import { useMoves } from '@/features/databases/moves'
import { WorkspaceMark } from '@/features/home/WorkspaceMark'
import { dueDay, localDay } from '@/features/home/feed'
import { useShortcuts } from '@/features/memories/keys'
import { pagePaths } from '@/features/pages/paths'
import { ShellPageContext, usePageTitle } from '@/features/shell/WorkspaceContext'
import { useWorkspaceLabel } from '@/features/shell/workspaceLabel'
import { cn } from '@/lib/cn'
import { formatDate } from '@/lib/format'
import { useToast } from '@/lib/toast'
import { taskCountsQuery, taskFeed } from './api'
import { groupTasks } from './group'
import type { Bucket, Task } from './group'
import { completeTask, setTaskStatus } from './write'

type StatusOption = Schemas['TaskStatusOption']
type TaskChange = { task: Task; option?: StatusOption }

export function TasksPage() {
  const shell = useContext(ShellPageContext)!
  const { t } = useTranslation('tasks')
  usePageTitle(t('title'))
  const scope = shell.allWorkspaces ? undefined : shell.workspace.id
  return <TaskList key={scope ?? 'all'} scope={scope} />
}

function Filter({
  label,
  value,
  options,
  onChange,
}: {
  label: string
  value: string
  options: Map<string, string>
  onChange: (value: string) => void
}) {
  return (
    <Select
      aria-label={label}
      value={value}
      onChange={(e) => onChange(e.target.value)}
      className="max-w-full [&_select]:h-(--control-sm) [&_select]:text-xs"
    >
      <option value="">{label}</option>
      {[...options.entries()]
        .sort((a, b) => a[1].localeCompare(b[1]))
        .map(([id, name]) => (
          <option key={id} value={id}>
            {name}
          </option>
        ))}
    </Select>
  )
}

function TaskStatusMenu({
  row,
  title,
  pending,
  onChange,
}: {
  row: Task
  title: string
  pending: boolean
  onChange: (option: StatusOption) => void
}) {
  const { t } = useTranslation('tasks')
  const [open, setOpen] = useState(false)
  const status = row.status
  // Where a status with rules may go is asked as the menu opens.
  const moves = useMoves(
    row.database_id,
    [{ id: row.id, value: status?.value }],
    open && Boolean(status?.editable && status.ruled),
  )
  if (!status?.options.length) return null
  // The moves are of every status of the database with rules: only its own say where it goes.
  const own = moves.data?.rows?.[row.id]?.filter((move) => move.property_id === status.property_id)
  const goes = (option: StatusOption) =>
    option.id === status.value ||
    !status.ruled ||
    // Without an answer the server judges the change as it is made.
    !own ||
    own.some((move) => move.option_id === option.id && move.state === 'allowed')
  const current = status.options.find((option) => option.id === status.value)
  const label = current?.name ?? t('noStatus')
  const pill = (
    <OptionPill
      className="max-w-24"
      option={{ name: label, color: (current?.color ?? 'default') as OptionColor }}
    />
  )
  if (!status.editable) return pill
  return (
    <DropdownMenu open={open} onOpenChange={setOpen}>
      <DropdownMenuTrigger asChild>
        <Button
          size="xs"
          variant="ghost"
          className="min-w-0 shrink px-1"
          aria-label={t('changeStatus', { title, status: label })}
        >
          {pill}
          <ChevronDown aria-hidden className="size-3 shrink-0" />
        </Button>
      </DropdownMenuTrigger>
      <DropdownMenuContent
        align="start"
        className="max-h-(--radix-dropdown-menu-content-available-height) overflow-y-auto"
      >
        <DropdownMenuRadioGroup value={status.value ?? ''}>
          {status.options.map((option) => (
            <DropdownMenuRadioItem
              key={option.id}
              value={option.id}
              textValue={option.name}
              disabled={pending || !goes(option)}
              onSelect={() => onChange(option)}
            >
              <OptionPill option={{ ...option, color: option.color as OptionColor }} />
            </DropdownMenuRadioItem>
          ))}
        </DropdownMenuRadioGroup>
      </DropdownMenuContent>
    </DropdownMenu>
  )
}

function TaskList({ scope }: { scope?: string }) {
  const { t, i18n } = useTranslation(['tasks', 'inbox', 'home', 'memories'])
  const label = useWorkspaceLabel()
  const shell = useContext(ShellPageContext)!
  const client = useQueryClient()
  const notify = useToast()
  const [by, setBy] = useState<'due' | 'database' | 'workspace'>('due')
  const [workspace, setWorkspace] = useState('')
  const [project, setProject] = useState('')
  const [database, setDatabase] = useState('')
  const [status, setStatus] = useState('')
  const [expanded, setExpanded] = useState(false)
  const [selection, setSelection] = useState('')
  const list = useRef<HTMLDivElement>(null)
  const today = localDay(new Date())
  const me = useMe().data!
  const time_zone = Intl.DateTimeFormat().resolvedOptions().timeZone
  const params = {
    workspace_id: scope ?? (workspace || undefined),
    project_id: project || undefined,
    database_id: database || undefined,
    status_name: status || undefined,
    time_zone,
  }
  const facets = useQuery(taskCountsQuery(me.user.id, scope, time_zone, today))
  const feed = taskFeed(client, me.user.id, params)
  const query = usePagedFeed(feed.key, feed.fetchPage)
  const all = facets.data ?? []
  const spaces = me.workspaces.filter((w) => all.some((row) => row.workspace_id === w.id))
  const byId = new Map(me.workspaces.map((w) => [w.id, w]))
  const inWorkspace = all.filter((row) => !workspace || workspace === row.workspace_id)
  const inProject = inWorkspace.filter((row) => !project || project === row.project_id)
  const inDatabase = inProject.filter((row) => !database || database === row.database_id)
  const matches = inDatabase.filter((row) => !status || status === row.status_name)
  const totals = new Map<string, number>()
  for (const row of matches) {
    const group =
      by === 'workspace' ? row.workspace_id : by === 'database' ? row.database_id : row.bucket
    totals.set(group, (totals.get(group) ?? 0) + row.count)
  }
  const mutate = useMutation({
    mutationFn: ({ task, option }: TaskChange) =>
      option ? setTaskStatus(client, task, option.id) : completeTask(client, task),
    onSuccess: (undo, { option }) => {
      if (undo)
        notify({
          title: t(!option || option.completes_task ? 'completed' : 'statusChanged'),
          action: {
            label: t('inbox:undo'),
            onClick: () => {
              void undo().catch((error: unknown) => reportError(error, 'statusFailed'))
            },
          },
        })
    },
    onError: (error, { option }) => reportError(error, option ? 'statusFailed' : 'failed'),
  })
  const pending = mutate.isPending ? mutate.variables : undefined
  const groups = groupTasks(
    query.pages.flatMap((page) =>
      page.tasks.flatMap((row) => {
        if (!byId.has(row.workspace_id)) return []
        if (
          row.id !== pending?.task.id ||
          row.version !== pending.task.version ||
          row.schema_version !== pending.task.schema_version
        )
          return [row]
        const option = pending.option
        if (!option || option.completes_task || (status && option.name !== status)) return []
        return [
          {
            ...row,
            status_name: option.name,
            status: row.status && { ...row.status, value: option.id },
          },
        ]
      }),
    ),
    by,
    today,
  )
  const ordered = groups.flatMap(([, rows]) => rows)
  const selected = ordered.find((row) => row.id === selection) ?? ordered[0]
  function reportError(error: unknown, message: 'failed' | 'statusFailed') {
    notify({ tone: 'error', title: t(message), description: errorMessage(error) })
    void client.invalidateQueries({ queryKey: ['tasks'] })
  }
  const refocus = useRef<string | null>(null)
  function change(task: Task, option?: StatusOption) {
    if (mutate.isPending) return
    if (option ? option.id === task.status?.value : task.complete_status == null) return
    if (!option || option.completes_task || (status && option.name !== status)) {
      const index = ordered.indexOf(task)
      const neighbour = ordered[index + 1] ?? ordered[index - 1]
      setSelection(neighbour?.id ?? '')
      // The row leaves the list: keyboard focus follows the selection instead of the page body.
      refocus.current = neighbour?.id ?? null
    }
    mutate.mutate({ task, option })
  }
  useEffect(() => {
    const id = refocus.current
    if (!id) return
    const target = list.current?.querySelector<HTMLAnchorElement>(`[data-task="${id}"]`)
    const active = document.activeElement
    if (!target || (active && active !== document.body && !list.current?.contains(active))) return
    refocus.current = null
    target.focus()
  })
  function move(by: number) {
    if (!selected) return
    const next = ordered[ordered.indexOf(selected) + by]
    if (next) list.current?.querySelector<HTMLAnchorElement>(`[data-task="${next.id}"]`)?.focus()
  }
  useShortcuts({
    j: () => move(1),
    k: () => move(-1),
    x: (e) => {
      if (!e.repeat && selected) change(selected)
    },
  })
  function chooseSpace(id: string) {
    setWorkspace(id)
    setProject('')
    setDatabase('')
    setStatus('')
  }
  const chips = expanded ? spaces : spaces.slice(0, 4)
  const filtered = Boolean(workspace || project || database || status)
  const databases = t('databaseCount', {
    count: new Set(matches.map((row) => row.database_id)).size,
  })
  const lead = !matches.length
    ? t('intro')
    : shell.allWorkspaces
      ? t('introAll', {
          databases,
          workspaces: t('workspaceCount', {
            count: new Set(matches.map((row) => row.workspace_id)).size,
          }),
        })
      : t('introSolo', { databases, workspace: label(shell.workspace) })
  if (query.error || facets.isError)
    return (
      <LoadError
        error={query.error ?? facets.error}
        onRetry={() => {
          query.retry()
          void facets.refetch()
        }}
      />
    )
  if (facets.isPending) return <ListLoading className="px-6" />
  return (
    <Page className="max-w-280" title={t('title')} lead={lead}>
      <div className="flex flex-wrap items-center gap-x-4 gap-y-2">
        <SegmentedControl
          label={t('group')}
          value={by}
          onValueChange={setBy}
          options={[
            { value: 'due', label: t('byDue') },
            { value: 'database', label: t('byDatabase') },
            { value: 'workspace', label: t('byWorkspace') },
          ]}
        />
        <div role="group" aria-label={t('workspace')} className="flex flex-wrap items-center gap-1">
          {shell.allWorkspaces ? (
            <>
              <Button
                size="xs"
                variant="ghost"
                aria-pressed={!workspace}
                onClick={() => chooseSpace('')}
              >
                {t('all')}
              </Button>
              {chips.map((w) => (
                <Button
                  key={w.id}
                  size="xs"
                  variant="secondary"
                  aria-pressed={workspace === w.id}
                  className="aria-pressed:bg-secondary-soft aria-pressed:text-secondary-text"
                  onClick={() => chooseSpace(w.id)}
                >
                  <WorkspaceMark workspace={w} />
                  {label(w)}
                </Button>
              ))}
              {!expanded && spaces.length > chips.length && (
                <Button
                  size="xs"
                  variant="ghost"
                  onClick={() => setExpanded(true)}
                  aria-label={t('home:feed.moreSpaces', { count: spaces.length - chips.length })}
                >
                  +{spaces.length - chips.length}
                </Button>
              )}
            </>
          ) : (
            <>
              <WorkspaceMark workspace={shell.workspace} />
              <span className="text-xs font-semibold">
                {t('only', { name: label(shell.workspace) })}
              </span>
              <Button size="xs" variant="ghost" onClick={shell.showAllWorkspaces}>
                {t('showAll')}
              </Button>
            </>
          )}
        </div>
        <span className="ml-auto hidden items-center gap-1 text-xs text-fg-subtle lg:inline-flex">
          <Kbd>J</Kbd>
          <Kbd>K</Kbd>
          {t('move')} <Kbd>X</Kbd>
          {t('done')}
        </span>
      </div>
      <div className="my-3 flex flex-wrap gap-2">
        <Filter
          label={t('project')}
          value={project}
          options={new Map(inWorkspace.map((r) => [r.project_id, r.project_name]))}
          onChange={(id) => {
            setProject(id)
            setDatabase('')
            setStatus('')
          }}
        />
        <Filter
          label={t('database')}
          value={database}
          options={
            new Map(inProject.map((r) => [r.database_id, r.database_title || t('untitled')]))
          }
          onChange={(id) => {
            setDatabase(id)
            setStatus('')
          }}
        />
        <Filter
          label={t('status')}
          value={status}
          options={
            new Map(
              inDatabase.flatMap((r) =>
                r.status_name ? [[r.status_name, r.status_name] as const] : [],
              ),
            )
          }
          onChange={setStatus}
        />
      </div>
      <div ref={list}>
        {query.loading && <ListLoading className="px-6" />}
        {groups.map(([key, rows]) => {
          const first = rows[0]!
          const heading =
            by === 'due'
              ? t(key as Bucket)
              : by === 'database'
                ? first.database_title || t('untitled')
                : label(byId.get(key)!)
          return (
            <section key={key} className="mt-5">
              <h2
                className={cn(
                  'flex items-center gap-2 border-b border-border pb-2 text-sm font-semibold',
                  by === 'due' && key === 'overdue' && 'text-danger-text',
                )}
              >
                {heading} <Count value={totals.get(key) ?? 0} />
              </h2>
              <ul>
                {rows.map((row) => {
                  const ws = byId.get(row.workspace_id)!
                  const day = dueDay(row)
                  const title = row.title || t('untitled')
                  return (
                    <li
                      key={row.id}
                      onFocus={() => setSelection(row.id)}
                      className={cn(
                        'flex items-center gap-2 rounded-sm border-b border-border px-1 py-2 sm:gap-3',
                        selected === row && 'bg-subtle',
                      )}
                    >
                      {row.status?.options.length ? (
                        // A task with states shows its state where the checkbox would be.
                        <span className="flex w-28 shrink-0">
                          <TaskStatusMenu
                            row={row}
                            title={title}
                            pending={mutate.isPending}
                            onChange={(option) => change(row, option)}
                          />
                        </span>
                      ) : (
                        <Checkbox
                          aria-label={t('complete', { title })}
                          checked={false}
                          disabled={row.complete_status == null || mutate.isPending}
                          onCheckedChange={() => change(row)}
                        />
                      )}
                      <Link
                        data-task={row.id}
                        data-navigation-intent
                        to={pagePaths.page(ws.slug, row.project_slug, row.id)}
                        className="min-w-0 flex-1 rounded-sm focus-visible:shadow-focus"
                      >
                        <span className="block truncate text-sm font-medium hover:underline">
                          {title}
                        </span>
                        <span className="flex flex-wrap items-center gap-x-1.5 text-xs text-fg-subtle">
                          <WorkspaceMark workspace={ws} />
                          {label(ws)} / {row.project_name}
                          <Database aria-hidden className="size-3" />
                          {row.database_title || t('untitled')}
                        </span>
                      </Link>
                      <span
                        className={cn(
                          'text-right text-xs tabular-nums text-fg-subtle',
                          day && day < today && 'text-danger-text',
                        )}
                      >
                        {day ? (
                          <time dateTime={day}>
                            {day === today
                              ? t('today')
                              : formatDate(day + 'T12:00:00', i18n.language)}
                          </time>
                        ) : (
                          t('undated')
                        )}
                      </span>
                    </li>
                  )
                })}
              </ul>
            </section>
          )
        })}
        {!query.loading && !ordered.length && (
          <div className="py-8 text-sm text-fg-muted">
            {t(filtered ? 'noMatches' : 'empty')}{' '}
            {filtered && (
              <Button size="xs" variant="ghost" onClick={() => chooseSpace('')}>
                {t('clear')}
              </Button>
            )}
          </div>
        )}
      </div>
      {query.loadMore && <Button onClick={query.loadMore}>{t('memories:list.loadMore')}</Button>}
      <p className="mt-5 flex items-center gap-2 text-xs text-fg-subtle">
        <CheckCircle2 aria-hidden className="size-4" />
        {t('note')}
      </p>
    </Page>
  )
}
