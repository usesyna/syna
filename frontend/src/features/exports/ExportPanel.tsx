import { useEffect, useRef } from 'react'
import { useTranslation } from 'react-i18next'
import { isApiError } from '@/api/client'
import { errorMessage } from '@/api/errors'
import { mayDo, useWorkspaces } from '@/api/hooks'
import { FormAlert } from '@/components/FormAlert'
import { LoadError } from '@/components/LoadError'
import { Button } from '@/components/ui/Button'
import { Skeleton } from '@/components/ui/Skeleton'
import { WhoMay } from '@/features/settings/WhoMay'
import { formatBytes, formatDate, formatDateTime, formatNumber } from '@/lib/format'
import { useToast } from '@/lib/toast'
import { countParts, downloadUrl, isRunning, stageOf, useExports, useRequestExport } from './api'
import type { Export } from './api'

interface ExportPanelProps {
  workspaceId: string
  /** Export only this project; the whole workspace when absent. */
  project?: { id: string; name: string }
}

/**
 * Take your knowledge with you: a button that prepares a file, its progress, what it holds and
 * leaves out, and the earlier ones to download while they last.
 */
export function ExportPanel({ workspaceId, project }: ExportPanelProps) {
  const { t } = useTranslation('settings')
  const { t: tExports } = useTranslation('exports')
  const notify = useToast()
  const workspace = useWorkspaces().find((item) => item.id === workspaceId)
  const exports = useExports(workspaceId)
  const request = useRequestExport(workspaceId)
  const scope = project?.id ?? null
  const mine = (exports.data ?? []).filter((row) => row.project_id === scope)
  const running = mine.find((row) => isRunning(row.status))
  const earlier = mine.filter((row) => !isRunning(row.status))

  // Says so when a file that was being prepared here is done.
  const waited = useRef<string | null>(null)
  const { data } = exports
  useEffect(() => {
    const own = data?.filter((row) => row.project_id === scope) ?? []
    const before = own.find((row) => row.id === waited.current)
    if (before?.status === 'ready') notify({ title: t('wsSharing.export.ready') })
    waited.current = own.find((row) => isRunning(row.status))?.id ?? null
  }, [data, scope, notify, t])

  return (
    <div className="grid max-w-170 grid-cols-[minmax(0,1fr)] gap-4">
      <div className="grid gap-2.5">
        {running ? (
          <RunningExport row={running} />
        ) : (
          <div>
            <Button
              className="max-[760px]:h-11"
              loading={request.isPending}
              disabled={exports.isPending || (workspace && !mayDo(workspace, 'export'))}
              onClick={() => request.mutate(scope)}
            >
              {t('wsSharing.export.prepare')}
            </Button>
          </div>
        )}
        {workspace ? <WhoMay workspace={workspace} action="export" /> : null}
        {request.isError ? <FormAlert>{requestError(request.error, tExports)}</FormAlert> : null}
        <p className="max-w-(--measure) text-sm text-pretty text-fg-muted">
          {t('wsSharing.export.help')}
        </p>
      </div>
      {exports.isPending ? (
        <Skeleton className="w-1/2" />
      ) : exports.isError ? (
        <LoadError
          error={exports.error}
          onRetry={() => void exports.refetch()}
          className="p-0 sm:p-0"
        />
      ) : earlier.length > 0 ? (
        <div>
          <h3 className="text-sm font-semibold text-fg">{t('wsSharing.export.made')}</h3>
          <ul aria-label={t('wsSharing.export.made')} className="divide-y divide-border">
            {earlier.map((row) => (
              <EarlierExport key={row.id} row={row} />
            ))}
          </ul>
        </div>
      ) : null}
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
  const { t } = useTranslation('settings')
  const { t: tExports } = useTranslation('exports')
  const stage = stageOf(row)
  const percent = row.status === 'queued' ? 0 : Math.max(0, Math.min(100, Math.round(row.progress)))
  const step =
    row.status === 'queued'
      ? tExports('running.queued')
      : stage
        ? tExports(`stage.${stage}`)
        : tExports('running.working')
  return (
    <div className="grid max-w-110 gap-2">
      <p className="font-semibold text-fg">{t('wsSharing.export.preparing')}</p>
      <div
        role="progressbar"
        aria-label={t('wsSharing.export.preparing')}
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
      <p aria-live="polite" className="text-sm text-fg-muted tabular-nums">
        {step}, {percent}%
      </p>
    </div>
  )
}

function EarlierExport({ row }: { row: Export }) {
  const { t, i18n } = useTranslation('settings')
  const { t: tExports } = useTranslation('exports')
  const url = downloadUrl(row)
  const holds = [
    ...countParts(row.counts).map(([key, value]) =>
      tExports(`counts.${key as 'pages'}`, {
        count: value,
        formatted: formatNumber(value, i18n.language),
      }),
    ),
    ...(row.size_bytes !== null ? [formatBytes(row.size_bytes, i18n.language)] : []),
  ].join(', ')
  const until =
    row.status === 'ready' && row.expires_at
      ? t('wsSharing.export.until', { date: formatDate(row.expires_at, i18n.language) })
      : ''
  return (
    <li className="flex min-h-11 flex-wrap items-center gap-x-3 gap-y-1 py-2">
      <div className="min-w-0 flex-[1_1_11rem] leading-snug">
        <p className="text-md text-fg">{formatDateTime(row.created_at, i18n.language)}</p>
        {row.status === 'failed' ? (
          <p role="alert" className="text-sm wrap-anywhere text-danger-text">
            {tExports(`failed.${failureKind(row)}`)} {row.error?.message ?? ''}
          </p>
        ) : (
          <p className="text-sm text-fg-muted">
            {row.status === 'ready'
              ? [holds, until].filter(Boolean).join('. ')
              : tExports('status.expired')}
          </p>
        )}
      </div>
      {row.status === 'ready' && url ? (
        <Button asChild size="sm" className="max-[760px]:h-11">
          <a href={url} download>
            {t('wsSharing.export.download')}
          </a>
        </Button>
      ) : null}
    </li>
  )
}

function failureKind(row: Export): 'no_access' | 'too_large' | 'failed' {
  const code = row.error?.code
  return code === 'no_access' || code === 'too_large' ? code : 'failed'
}
