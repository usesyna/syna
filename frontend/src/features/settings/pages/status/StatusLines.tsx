import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { api, ApiError, unwrap } from '@/api/client'
import { errorMessage } from '@/api/errors'
import { FormAlert } from '@/components/FormAlert'
import { Button } from '@/components/ui/Button'
import { adminKeys } from '@/features/admin/api'
import { LOW_DISK_RATIO, workspacesOf } from '@/features/admin/status'
import type { InstanceStatus } from '@/features/admin/status'
import { cn } from '@/lib/cn'
import { formatBytes, formatNumber, formatRelative } from '@/lib/format'
import { useToast } from '@/lib/toast'
import { Help } from '../../lines/controls'
import { Line } from '../../lines/Line'
import { Item, Items, touch } from '../pieces'
import { Alarm, Command, Facts, Numbers } from './parts'
import { taskKind } from './tasks'
import type { TaskKind } from './tasks'

/** Undefined while it loads: each line shows its soft bar. */
interface StatusProps {
  status: InstanceStatus | undefined
}

type Job = InstanceStatus['failed_jobs'][number]

export function FailedJobsLine({ status }: StatusProps) {
  const { t } = useTranslation('settings')
  const jobs = status?.failed_jobs
  return (
    <Line
      id="server.failedJobs"
      value={
        jobs &&
        (jobs.length ? (
          <Alarm>{t('serverStatus.failed.value', { count: jobs.length })}</Alarm>
        ) : (
          t('serverStatus.failed.none')
        ))
      }
    >
      {jobs?.length ? (
        <Items>
          {jobs.map((job) => (
            <FailedJob key={job.id} job={job} />
          ))}
        </Items>
      ) : (
        <Help>{t('serverStatus.failed.empty')}</Help>
      )}
    </Line>
  )
}

function FailedJob({ job }: { job: Job }) {
  const { t, i18n } = useTranslation('settings')
  const queryClient = useQueryClient()
  const notify = useToast()
  const retry = useMutation({
    mutationFn: () =>
      unwrap(
        api.POST('/api/v1/instance/status/jobs/{job_id}/retry', {
          params: { path: { job_id: job.id } },
        }),
      ),
    onSuccess: async () => {
      notify({ title: t('serverStatus.failed.retried') })
      await queryClient.invalidateQueries({ queryKey: adminKeys.status })
    },
    onError: async (error) => {
      // The entry is gone: say why outside it, and read the list again.
      if (!(error instanceof ApiError) || error.code !== 'job.already_queued') return
      notify({ title: errorMessage(error) })
      await queryClient.invalidateQueries({ queryKey: adminKeys.status })
    },
  })
  const name = t(`serverStatus.tasks.${taskKind(job.task_name)}`)
  return (
    <Item
      title={
        <>
          {name} <span className="font-mono text-xs text-fg-subtle">{job.task_name}</span>
        </>
      }
      sub={
        <>
          {/* The error is the server's own, in its own language. */}
          {job.error ? <span className="line-clamp-4">{job.error}</span> : null}
          <span className="block">
            {job.failed_at
              ? t('serverStatus.failed.attempts', {
                  count: job.attempts,
                  when: formatRelative(job.failed_at, i18n.language),
                })
              : t('serverStatus.failed.attemptsOnly', { count: job.attempts })}
          </span>
          {retry.isError ? <FormAlert>{errorMessage(retry.error)}</FormAlert> : null}
        </>
      }
      end={
        <Button
          size="sm"
          className={touch}
          loading={retry.isPending}
          aria-label={t('serverStatus.failed.retryNamed', { name })}
          onClick={() => retry.mutate()}
        >
          {t('serverStatus.failed.retry')}
        </Button>
      }
    />
  )
}

export function WorkerLine({ status }: StatusProps) {
  const { t, i18n } = useTranslation('settings')
  const worker = status?.worker
  const latest = worker?.workers[0]
  const running = worker?.running && latest
  const several = worker && worker.workers.length > 1
  return (
    <Line
      id="server.worker"
      fixed={!worker || Boolean(running)}
      value={
        worker &&
        (running ? (
          t('serverStatus.worker.running', {
            when: formatRelative(latest.last_heartbeat, i18n.language),
          })
        ) : (
          <Alarm>{t('serverStatus.worker.stopped')}</Alarm>
        ))
      }
      why={
        running ? (
          <>
            {t('serverStatus.worker.what')}{' '}
            {several ? t('serverStatus.worker.several', { count: worker.workers.length }) : null}
          </>
        ) : undefined
      }
    >
      <div className="grid justify-items-start gap-2">
        <Help>{t('serverStatus.worker.help')}</Help>
        <Command>syna worker</Command>
      </div>
    </Line>
  )
}

export function QueueLine({ status }: StatusProps) {
  const { t, i18n } = useTranslation('settings')
  const queue = status?.queue
  const number = (value: number) => formatNumber(value, i18n.language)
  const waiting = queue?.reduce((sum, row) => sum + row.waiting, 0) ?? 0
  const kinds = new Map<
    TaskKind,
    { names: Set<string>; waiting: number; running: number; failed: number }
  >()
  for (const row of queue ?? []) {
    const kind = taskKind(row.task_name)
    const sum = kinds.get(kind) ?? { names: new Set(), waiting: 0, running: 0, failed: 0 }
    sum.names.add(row.task_name)
    sum.waiting += row.waiting
    sum.running += row.running
    sum.failed += row.failed
    kinds.set(kind, sum)
  }
  return (
    <Line
      id="server.queue"
      value={
        queue &&
        (waiting
          ? t('serverStatus.queue.value', { count: waiting, formatted: number(waiting) })
          : t('serverStatus.queue.none'))
      }
    >
      <div className="grid gap-3">
        {kinds.size ? (
          <Numbers
            label={t('serverStatus.queue.label')}
            columns={[
              t('serverStatus.queue.job'),
              t('serverStatus.queue.waiting'),
              t('serverStatus.queue.running'),
              t('serverStatus.queue.failed'),
            ]}
            rows={[...kinds].map(([kind, row]) => ({
              key: kind,
              name: (
                <>
                  {t(`serverStatus.tasks.${kind}`)}
                  <span className="block font-mono text-xs text-fg-subtle">
                    {[...row.names].join(', ')}
                  </span>
                </>
              ),
              cells: [number(row.waiting), number(row.running), number(row.failed)],
            }))}
          />
        ) : null}
        <Help>{t('serverStatus.queue.help')}</Help>
      </div>
    </Line>
  )
}

export function DatabaseLine({ status }: StatusProps) {
  const { t } = useTranslation('settings')
  const versions = status?.migrations
  const now = versions?.up_to_date
  return (
    <Line
      id="server.database"
      value={
        versions &&
        (now ? (
          t('serverStatus.database.ok')
        ) : (
          <Alarm>{t(`serverStatus.database.${now === false ? 'behind' : 'unknown'}`)}</Alarm>
        ))
      }
    >
      {versions ? (
        <div className="grid justify-items-start gap-3">
          <Facts
            facts={[
              {
                name: t('serverStatus.database.current'),
                value: (
                  <span className="font-mono">
                    {versions.current.join(', ') || t('serverStatus.database.noVersion')}
                  </span>
                ),
              },
              {
                name: t('serverStatus.database.expected'),
                value: (
                  <span className="font-mono">
                    {versions.expected?.join(', ') || t('serverStatus.database.noVersion')}
                  </span>
                ),
              },
            ]}
          />
          <Help>{t('serverStatus.database.help')}</Help>
          {now ? null : (
            <>
              <Help>{t(`serverStatus.database.${now === false ? 'command' : 'unknownHelp'}`)}</Help>
              <Command>make migrate</Command>
            </>
          )}
        </div>
      ) : null}
    </Line>
  )
}

export function DiskLine({ status }: StatusProps) {
  const { t, i18n } = useTranslation('settings')
  const storage = status?.storage
  const size = (value: number) => formatBytes(value, i18n.language)
  const total = storage?.disk_total_bytes ?? null
  const free = storage?.disk_free_bytes ?? null
  const known = total !== null && total > 0 && free !== null
  const low = known && free / total < LOW_DISK_RATIO
  const numbers = known ? { free: size(free), total: size(total) } : null
  return (
    <Line
      id="server.disk"
      value={
        storage &&
        (!numbers ? (
          t('serverStatus.disk.unknown', { size: size(storage.bytes) })
        ) : low ? (
          <Alarm>{t('serverStatus.disk.low', numbers)}</Alarm>
        ) : (
          t('serverStatus.disk.value', numbers)
        ))
      }
    >
      {storage ? (
        <div className="grid gap-3">
          {known ? (
            <div
              role="meter"
              aria-label={t('serverStatus.disk.used')}
              aria-valuemin={0}
              aria-valuemax={total}
              aria-valuenow={total - free}
              aria-valuetext={t('serverStatus.disk.value', numbers!)}
              className="h-2 overflow-hidden rounded-full bg-muted"
            >
              <div
                className={cn('h-full rounded-full', low ? 'bg-accent' : 'bg-secondary')}
                style={{ width: `${Math.min(100, ((total - free) / total) * 100)}%` }}
              />
            </div>
          ) : null}
          {low ? <Help>{t('serverStatus.disk.lowHelp')}</Help> : null}
          <Numbers
            label={t('serverStatus.disk.label')}
            columns={[
              t('serverStatus.disk.workspace'),
              t('serverStatus.disk.files'),
              t('serverStatus.disk.size'),
              t('serverStatus.disk.trash'),
            ]}
            rows={[
              ...workspacesOf(storage).map((row) => ({
                key: row.workspace_id,
                name: (
                  <>
                    {row.name}
                    {row.kind === 'personal' ? (
                      <span className="text-fg-subtle"> {t('serverStatus.disk.personal')}</span>
                    ) : null}
                  </>
                ),
                files: row.attachments,
                bytes: row.bytes,
                trashed: row.trashed_bytes,
              })),
              {
                key: 'all',
                name: <b className="font-semibold">{t('serverStatus.disk.all')}</b>,
                files: storage.attachments,
                bytes: storage.bytes,
                trashed: storage.trashed_bytes,
              },
            ].map(({ key, name, files, bytes, trashed }) => ({
              key,
              name,
              cells: [
                formatNumber(files, i18n.language),
                size(bytes),
                trashed ? size(trashed) : t('serverStatus.disk.nothing'),
              ],
            }))}
          />
          <Help>{t('serverStatus.disk.help')}</Help>
        </div>
      ) : null}
    </Line>
  )
}
