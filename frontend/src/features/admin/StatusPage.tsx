import { useMutation, useQueryClient } from '@tanstack/react-query'
import { CircleCheck, RefreshCw, TriangleAlert } from 'lucide-react'
import { useState } from 'react'
import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { api, ApiError, unwrap } from '@/api/client'
import { errorMessage } from '@/api/errors'
import { ListLoading } from '@/components/ListLoading'
import { LoadError } from '@/components/LoadError'
import { StackedField, StackedItem, StackedList } from '@/components/StackedList'
import { Badge } from '@/components/ui/Badge'
import { Button } from '@/components/ui/Button'
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '@/components/ui/Table'
import { cn } from '@/lib/cn'
import { formatBytes, formatDateTime, formatNumber, formatRelative } from '@/lib/format'
import { useToast } from '@/lib/toast'
import { NARROW_SCREEN, useMediaQuery } from '@/lib/useMediaQuery'
import { AdminPage } from './AdminPage'
import { adminKeys, useInstanceStatus } from './api'
import { humanize, issuesOf, LOW_DISK_RATIO, workspacesOf } from './status'
import type { InstanceStatus, Issue } from './status'

/** A refresh the session or the role no longer allows must not leave old figures on screen. */
function isAuthorizationError(error: unknown): boolean {
  return error instanceof ApiError && (error.status === 401 || error.status === 403)
}

export function StatusPage() {
  const { t, i18n } = useTranslation('admin')
  const status = useInstanceStatus()
  // The cache keeps the last good snapshot across failures: once access was refused, a later
  // transient error must not bring it back before a refresh succeeds.
  const [refused, setRefused] = useState(false)
  if (isAuthorizationError(status.error) && !refused) setRefused(true)
  else if (refused && !status.isError && !status.isPending) setRefused(false)
  return (
    <AdminPage
      title={t('status.title')}
      lead={t('status.lead')}
      actions={
        <Button loading={status.isFetching} onClick={() => void status.refetch()}>
          <RefreshCw aria-hidden />
          {t('status.refresh')}
        </Button>
      }
    >
      {status.isPending ? (
        <ListLoading rows={6} />
      ) : status.isError && (!status.data || refused) ? (
        <LoadError error={status.error} onRetry={status.refetch} className="p-0 sm:p-0" />
      ) : (
        <>
          {status.isError ? (
            <p
              role="alert"
              className="mb-3 rounded-md bg-warning-soft px-4 py-3 text-sm text-warning-text"
            >
              {t('status.refreshFailed')}
            </p>
          ) : null}
          <Summary status={status.data} />
          <p className="mt-2 text-xs text-fg-subtle">
            {t('status.checkedAt', {
              time: formatDateTime(new Date(status.dataUpdatedAt), i18n.language),
            })}
          </p>
          <div className="mt-10 grid gap-10">
            <WorkerSection status={status.data} />
            <FailedJobsSection status={status.data} />
            <QueueSection status={status.data} />
            <MigrationsSection status={status.data} />
            <StorageSection status={status.data} />
            <ExtraSections status={status.data} />
          </div>
        </>
      )}
    </AdminPage>
  )
}

function Summary({ status }: { status: InstanceStatus }) {
  const { t } = useTranslation('admin')
  const issues = issuesOf(status)
  if (issues.length === 0) {
    return (
      <div
        role="status"
        className="flex items-start gap-2.5 rounded-md bg-success-soft px-4 py-3 text-success-text"
      >
        <CircleCheck aria-hidden className="mt-0.5" />
        <div>
          <p className="font-semibold">{t('status.allGood')}</p>
          <p className="text-sm">{t('status.allGoodBody')}</p>
        </div>
      </div>
    )
  }
  return (
    <div role="status" className="rounded-md bg-warning-soft px-4 py-3 text-warning-text">
      <p className="flex items-center gap-2.5 font-semibold">
        <TriangleAlert aria-hidden />
        {t('status.attention', { count: issues.length })}
      </p>
      <ul className="mt-2 grid list-disc gap-1.5 pl-11 text-sm">
        {issues.map((issue) => (
          <li key={`${issue.kind}-${'name' in issue ? issue.name : ''}`}>
            <IssueText issue={issue} />
          </li>
        ))}
      </ul>
    </div>
  )
}

function IssueText({ issue }: { issue: Issue }) {
  const { t } = useTranslation('admin')
  switch (issue.kind) {
    case 'failedJobs':
      return <>{t('status.issue.failedJobs', { count: issue.count })}</>
    case 'diskLow':
      return <>{t('status.issue.diskLow', { percent: Math.round(issue.freeRatio * 100) })}</>
    case 'section':
      return <>{t('status.issue.section', { name: humanize(issue.name) })}</>
    default:
      return <>{t(`status.issue.${issue.kind}`)}</>
  }
}

function Section({
  title,
  state,
  children,
}: {
  title: string
  state: 'ok' | 'problem' | 'unknown'
  children: ReactNode
}) {
  const { t } = useTranslation('admin')
  return (
    <section>
      <div className="mb-2 flex flex-wrap items-center gap-x-3 gap-y-1">
        <h2 className="font-display text-xl font-semibold tracking-heading">{title}</h2>
        <Badge tone={state === 'ok' ? 'success' : state === 'problem' ? 'warning' : 'neutral'}>
          {t(`status.state.${state}`)}
        </Badge>
      </div>
      <div className="text-fg-muted">{children}</div>
    </section>
  )
}

function Code({ children }: { children: ReactNode }) {
  return (
    <code className="rounded-xs bg-muted px-1 py-0.5 font-mono text-[0.9em] text-fg">
      {children}
    </code>
  )
}

function WorkerSection({ status }: { status: InstanceStatus }) {
  const { t, i18n } = useTranslation('admin')
  const { worker } = status
  const latest = worker.workers[0]
  return (
    <Section title={t('status.worker.title')} state={worker.running ? 'ok' : 'problem'}>
      {worker.running && latest ? (
        <p>
          {t('status.worker.running', {
            count: worker.workers.length,
            time: formatRelative(latest.last_heartbeat, i18n.language),
          })}
        </p>
      ) : (
        <p>
          {t('status.worker.stopped')} <Code>syna worker</Code> {t('status.worker.stoppedAfter')}
        </p>
      )}
    </Section>
  )
}

function FailedJobsSection({ status }: { status: InstanceStatus }) {
  const { t } = useTranslation('admin')
  const jobs = status.failed_jobs
  const narrow = useMediaQuery(NARROW_SCREEN)
  return (
    <Section title={t('status.failed.title')} state={jobs.length ? 'problem' : 'ok'}>
      {jobs.length === 0 ? (
        <p>{t('status.failed.none')}</p>
      ) : (
        <>
          <p className="mb-3">{t('status.failed.help')}</p>
          {narrow ? (
            <StackedList>
              {jobs.map((job) => (
                <StackedItem
                  key={job.id}
                  title={<span className="font-medium text-fg">{humanize(job.task_name)}</span>}
                  actions={<RetryButton jobId={job.id} task={job.task_name} />}
                >
                  <StackedField label={t('status.failed.when')}>
                    <FailedAt value={job.failed_at} />
                  </StackedField>
                  {job.error ? <ErrorText text={job.error} /> : null}
                </StackedItem>
              ))}
            </StackedList>
          ) : (
            <div className="relative overflow-x-auto">
              <Table>
                <TableHeader>
                  <TableRow>
                    <TableHead>{t('status.failed.task')}</TableHead>
                    <TableHead>{t('status.failed.when')}</TableHead>
                    <TableHead numeric>{t('status.failed.attempts')}</TableHead>
                    <TableHead>
                      <span className="sr-only">{t('status.failed.retry')}</span>
                    </TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {jobs.map((job) => (
                    <TableRow key={job.id}>
                      <TableCell className="py-2 whitespace-normal">
                        <span className="font-medium text-fg">{humanize(job.task_name)}</span>
                        {job.error ? <ErrorText text={job.error} /> : null}
                      </TableCell>
                      <TableCell variant="date">
                        <FailedAt value={job.failed_at} />
                      </TableCell>
                      <TableCell variant="num">{job.attempts}</TableCell>
                      <TableCell className="text-right">
                        <RetryButton jobId={job.id} task={job.task_name} />
                      </TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            </div>
          )}
        </>
      )}
    </Section>
  )
}

function ErrorText({ text }: { text: string }) {
  return (
    <span className="mt-0.5 line-clamp-2 block max-w-120 font-mono text-xs break-words text-fg-subtle">
      {text}
    </span>
  )
}

function FailedAt({ value }: { value: string | null }) {
  const { t, i18n } = useTranslation('admin')
  return <>{value ? formatRelative(value, i18n.language) : t('status.failed.unknownTime')}</>
}

function RetryButton({ jobId, task }: { jobId: number; task: string }) {
  const { t } = useTranslation('admin')
  const queryClient = useQueryClient()
  const notify = useToast()
  const retry = useMutation({
    mutationFn: () =>
      unwrap(
        api.POST('/api/v1/instance/status/jobs/{job_id}/retry', {
          params: { path: { job_id: jobId } },
        }),
      ),
    onSuccess: async () => {
      await queryClient.invalidateQueries({ queryKey: adminKeys.status })
      notify({ title: t('status.failed.retried', { task: humanize(task) }) })
    },
    onError: (error) => notify({ tone: 'error', title: errorMessage(error) }),
  })
  return (
    <Button
      size="sm"
      loading={retry.isPending}
      aria-label={t('status.failed.retryLabel', { task: humanize(task) })}
      onClick={() => retry.mutate()}
    >
      {t('status.failed.retry')}
    </Button>
  )
}

function QueueSection({ status }: { status: InstanceStatus }) {
  const { t, i18n } = useTranslation('admin')
  const waiting = status.queue.reduce((sum, row) => sum + row.waiting, 0)
  const narrow = useMediaQuery(NARROW_SCREEN)
  const language = i18n.language
  return (
    <Section title={t('status.queue.title')} state="ok">
      {status.queue.length === 0 ? (
        <p>{t('status.queue.empty')}</p>
      ) : (
        <>
          <p className="mb-3">
            {t('status.queue.summary', { count: waiting })} {t('status.queue.help')}
          </p>
          {narrow ? (
            <StackedList>
              {status.queue.map((row) => (
                <StackedItem
                  key={`${row.task_name}-${row.queue}`}
                  title={<span className="font-medium text-fg">{humanize(row.task_name)}</span>}
                >
                  <StackedField label={t('status.queue.waiting')}>
                    {formatNumber(row.waiting, language)}
                  </StackedField>
                  <StackedField label={t('status.queue.running')}>
                    {formatNumber(row.running, language)}
                  </StackedField>
                </StackedItem>
              ))}
            </StackedList>
          ) : (
            <div className="relative overflow-x-auto">
              <Table>
                <TableHeader>
                  <TableRow>
                    <TableHead>{t('status.queue.task')}</TableHead>
                    <TableHead numeric>{t('status.queue.waiting')}</TableHead>
                    <TableHead numeric>{t('status.queue.running')}</TableHead>
                    <TableHead numeric>{t('status.queue.failed')}</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {status.queue.map((row) => (
                    <TableRow key={`${row.task_name}-${row.queue}`}>
                      <TableCell className="font-medium text-fg">
                        {humanize(row.task_name)}
                      </TableCell>
                      <TableCell variant="num">{formatNumber(row.waiting, language)}</TableCell>
                      <TableCell variant="num">{formatNumber(row.running, language)}</TableCell>
                      <TableCell variant="num">{formatNumber(row.failed, language)}</TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            </div>
          )}
        </>
      )}
    </Section>
  )
}

function MigrationsSection({ status }: { status: InstanceStatus }) {
  const { t } = useTranslation('admin')
  const { migrations } = status
  const state =
    migrations.up_to_date === true ? 'ok' : migrations.up_to_date === false ? 'problem' : 'unknown'
  return (
    <Section title={t('status.migrations.title')} state={state}>
      {state === 'ok' ? (
        <p>{t('status.migrations.ok')}</p>
      ) : state === 'problem' ? (
        <p>
          {t('status.migrations.behind')} <Code>make migrate</Code>{' '}
          {t('status.migrations.behindAfter')}
        </p>
      ) : (
        <p>{t('status.migrations.unknown')}</p>
      )}
      <p className="mt-1 text-xs text-fg-subtle">
        {t('status.migrations.revisions', {
          current: migrations.current.join(', ') || '–',
          expected: migrations.expected?.join(', ') ?? '–',
        })}
      </p>
    </Section>
  )
}

function StorageSection({ status }: { status: InstanceStatus }) {
  const { t, i18n } = useTranslation('admin')
  const { storage } = status
  const workspaces = workspacesOf(storage)
  const language = i18n.language
  const total = storage.disk_total_bytes
  const free = storage.disk_free_bytes
  const used = total !== null && free !== null ? total - free : null
  const low = total && free !== null ? free / total < LOW_DISK_RATIO : false
  return (
    <Section title={t('status.storage.title')} state={low ? 'problem' : 'ok'}>
      <p>
        {t('status.storage.files', {
          count: storage.attachments,
          size: formatBytes(storage.bytes, language),
        })}{' '}
        {storage.trashed_bytes > 0
          ? t('status.storage.trash', { size: formatBytes(storage.trashed_bytes, language) })
          : null}
      </p>
      {workspaces.length > 0 ? (
        <table className="mt-3 w-full max-w-110 text-sm">
          <caption className="pb-1 text-left text-xs text-fg-subtle">
            {t('status.storage.byWorkspace')}
          </caption>
          <thead className="text-left text-xs text-fg-subtle">
            <tr>
              <th scope="col" className="py-1 pr-3 font-medium">
                {t('status.storage.workspace')}
              </th>
              <th scope="col" className="py-1 pr-3 text-right font-medium">
                {t('status.storage.filesColumn')}
              </th>
              <th scope="col" className="py-1 pr-3 text-right font-medium">
                {t('status.storage.sizeColumn')}
              </th>
              <th scope="col" className="py-1 text-right font-medium">
                {t('status.storage.trashColumn')}
              </th>
            </tr>
          </thead>
          <tbody>
            {workspaces.map((workspace) => (
              <tr key={workspace.workspace_id} className="border-t border-border">
                <th
                  scope="row"
                  className="py-1 pr-3 text-left font-normal [overflow-wrap:anywhere]"
                >
                  {workspace.name}
                </th>
                <td className="py-1 pr-3 text-right tabular-nums">{workspace.attachments}</td>
                <td className="py-1 pr-3 text-right tabular-nums">
                  {formatBytes(workspace.bytes, language)}
                </td>
                <td className="py-1 text-right tabular-nums">
                  {formatBytes(workspace.trashed_bytes, language)}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      ) : null}
      {total && used !== null && free !== null ? (
        <div className="mt-3 max-w-110">
          <div
            role="meter"
            aria-valuemin={0}
            aria-valuemax={total}
            aria-valuenow={used}
            aria-label={t('status.storage.disk')}
            aria-valuetext={t('status.storage.diskText', {
              free: formatBytes(free, language),
              total: formatBytes(total, language),
            })}
            className="h-2 overflow-hidden rounded-full bg-muted"
          >
            <div
              className={cn('h-full rounded-full', low ? 'bg-warning' : 'bg-secondary')}
              style={{ width: `${Math.min(100, (used / total) * 100)}%` }}
            />
          </div>
          <p className="mt-1.5 text-sm">
            {t('status.storage.diskText', {
              free: formatBytes(free, language),
              total: formatBytes(total, language),
            })}
            {low ? ` ${t('status.storage.lowHelp')}` : ''}
          </p>
        </div>
      ) : (
        <p className="mt-1 text-sm">{t('status.storage.diskUnknown')}</p>
      )}
    </Section>
  )
}

/** Sections other parts of Syna add: a name and a few numbers, or an error. */
function ExtraSections({ status }: { status: InstanceStatus }) {
  const { t, i18n } = useTranslation('admin')
  const entries = Object.entries(status.sections)
  if (entries.length === 0) return null
  return (
    <>
      {entries.map(([name, value]) => {
        const failed = Boolean(value && typeof value === 'object' && 'error' in value)
        const fields =
          value && typeof value === 'object' && !failed
            ? Object.entries(value as Record<string, unknown>).filter(
                ([, item]) => typeof item === 'number' || typeof item === 'string',
              )
            : []
        return (
          <Section key={name} title={humanize(name)} state={failed ? 'problem' : 'ok'}>
            {failed ? (
              <p>{t('status.sectionFailed')}</p>
            ) : typeof value === 'number' ? (
              <p>{formatNumber(value, i18n.language)}</p>
            ) : (
              <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-1 text-sm">
                {fields.map(([key, item]) => (
                  <div key={key} className="contents">
                    <dt className="text-fg-subtle">{humanize(key)}</dt>
                    <dd className="tabular-nums">
                      {typeof item === 'number' ? formatNumber(item, i18n.language) : String(item)}
                    </dd>
                  </div>
                ))}
              </dl>
            )}
          </Section>
        )
      })}
    </>
  )
}
