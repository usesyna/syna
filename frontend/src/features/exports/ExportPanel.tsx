import { Download, Package } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { isApiError } from '@/api/client'
import { errorMessage } from '@/api/errors'
import { FormAlert } from '@/components/FormAlert'
import { ListLoading } from '@/components/ListLoading'
import { LoadError } from '@/components/LoadError'
import { Button } from '@/components/ui/Button'
import { DotSeparator } from '@/components/ui/Citation'
import { cn } from '@/lib/cn'
import { formatBytes, formatDateTime, formatNumber } from '@/lib/format'
import { countParts, downloadUrl, isRunning, stageOf, useExports, useRequestExport } from './api'
import type { Export } from './api'

interface ExportPanelProps {
  workspaceId: string
  /** Export only this project; the whole workspace when absent. */
  project?: { id: string; name: string }
}

/**
 * Take your knowledge with you: what an export holds and leaves out, a button to ask for one,
 * its progress while it is prepared, and the earlier ones to download while they last.
 */
export function ExportPanel({ workspaceId, project }: ExportPanelProps) {
  const { t } = useTranslation('exports')
  const exports = useExports(workspaceId)
  const request = useRequestExport(workspaceId)
  const scope = project?.id ?? null
  const mine = (exports.data ?? []).filter((row) => row.project_id === scope)
  const running = mine.filter((row) => isRunning(row.status))
  const earlier = mine.filter((row) => !isRunning(row.status))

  return (
    <div className="grid max-w-170 gap-5">
      <div className="grid gap-2 text-fg-muted">
        <p>{project ? t('what.project', { project: project.name }) : t('what.workspace')}</p>
        <p>{t('what.access')}</p>
        <p>{t('what.left')}</p>
      </div>

      <div className="flex flex-wrap items-center gap-3">
        <Button variant="primary" loading={request.isPending} onClick={() => request.mutate(scope)}>
          <Package aria-hidden />
          {project ? t('request.project') : t('request.workspace')}
        </Button>
        <span className="text-sm text-fg-subtle">{t('request.background')}</span>
      </div>
      {request.isError ? <FormAlert>{requestError(request.error, t)}</FormAlert> : null}

      {exports.isPending ? (
        <ListLoading rows={2} />
      ) : exports.isError ? (
        <LoadError
          error={exports.error}
          onRetry={() => void exports.refetch()}
          className="p-0 sm:p-0"
        />
      ) : (
        <>
          {running.map((row) => (
            <RunningExport key={row.id} row={row} />
          ))}
          {earlier.length > 0 ? (
            <div>
              <h3 className="mb-1 text-sm font-semibold text-fg">{t('earlier.title')}</h3>
              <ul aria-label={t('earlier.title')} className="border-t border-border">
                {earlier.map((row) => (
                  <EarlierExport key={row.id} row={row} />
                ))}
              </ul>
            </div>
          ) : running.length === 0 ? (
            <p className="text-sm text-fg-subtle">{t('earlier.none')}</p>
          ) : null}
        </>
      )}
    </div>
  )
}

function requestError(error: unknown, t: (key: 'request.tooMany') => string): string {
  if (
    isApiError(error) &&
    (error.code === 'export.too_many' || error.code === 'export.in_progress')
  ) {
    return t('request.tooMany')
  }
  return errorMessage(error)
}

function RunningExport({ row }: { row: Export }) {
  const { t } = useTranslation('exports')
  const stage = stageOf(row)
  const percent = row.status === 'queued' ? 0 : Math.max(0, Math.min(100, Math.round(row.progress)))
  const label =
    row.status === 'queued'
      ? t('running.queued')
      : stage
        ? t(`stage.${stage}`)
        : t('running.working')
  return (
    <div className="grid gap-2 rounded-lg bg-glass-control px-4 py-3 shadow-[inset_0_0_0_1px_var(--glass-divider)]">
      <div className="flex items-baseline justify-between gap-3 text-sm">
        <span className="font-semibold text-fg">{t('running.title')}</span>
        <span aria-live="polite" className="text-fg-muted tabular-nums">
          {label} · {percent}%
        </span>
      </div>
      <div
        role="progressbar"
        aria-label={t('running.title')}
        aria-valuemin={0}
        aria-valuemax={100}
        aria-valuenow={percent}
        className="h-1.5 overflow-hidden rounded-full bg-muted"
      >
        <div
          className="h-full rounded-full bg-secondary transition-[width] duration-700 ease-out motion-reduce:transition-none"
          style={{ width: `${percent}%` }}
        />
      </div>
      <p className="text-xs text-fg-subtle">{t('running.hint')}</p>
    </div>
  )
}

function EarlierExport({ row }: { row: Export }) {
  const { t, i18n } = useTranslation('exports')
  const url = downloadUrl(row)
  const counts = countParts(row.counts)
  return (
    <li className="grid gap-x-4 gap-y-1 border-b border-border py-3 sm:grid-cols-[minmax(0,1fr)_auto]">
      <div className="min-w-0">
        <p className="flex flex-wrap items-center gap-x-2 gap-y-1 text-sm font-semibold text-fg">
          {formatDateTime(row.created_at, i18n.language)}
          <StatusWord row={row} />
        </p>
        {row.status === 'failed' ? (
          <p role="alert" className={cn('mt-1 text-sm text-danger-text')}>
            <span className="font-semibold">{t(`failed.${failureKind(row)}`)}</span>{' '}
            {row.error?.message ?? ''}
          </p>
        ) : (
          <p className="mt-1 flex flex-wrap items-center gap-x-2 gap-y-1 text-xs text-fg-subtle">
            {row.size_bytes !== null ? (
              <span>{formatBytes(row.size_bytes, i18n.language)}</span>
            ) : null}
            {row.status === 'ready' && row.expires_at ? (
              <>
                {row.size_bytes !== null ? <DotSeparator /> : null}
                <span>
                  {t('earlier.until', { date: formatDateTime(row.expires_at, i18n.language) })}
                </span>
              </>
            ) : null}
            {counts.length > 0 ? (
              <>
                <DotSeparator />
                <span>
                  {counts
                    .map(([key, value]) =>
                      t(`counts.${key as 'pages'}`, {
                        count: value,
                        formatted: formatNumber(value, i18n.language),
                      }),
                    )
                    .join(', ')}
                </span>
              </>
            ) : null}
          </p>
        )}
      </div>
      {row.status === 'ready' && url ? (
        <div className="flex items-start">
          <Button asChild size="sm">
            <a href={url} download>
              <Download aria-hidden />
              {t('earlier.download')}
            </a>
          </Button>
        </div>
      ) : null}
    </li>
  )
}

function StatusWord({ row }: { row: Export }) {
  const { t } = useTranslation('exports')
  if (row.status === 'ready') return null
  return (
    <span className="rounded-xs bg-muted px-1.5 py-0.5 text-2xs font-semibold text-fg-muted">
      {t(`status.${row.status === 'failed' ? 'failed' : 'expired'}`)}
    </span>
  )
}

function failureKind(row: Export): 'no_access' | 'too_large' | 'failed' {
  const code = row.error?.code
  return code === 'no_access' || code === 'too_large' ? code : 'failed'
}
