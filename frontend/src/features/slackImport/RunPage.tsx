import { useTranslation } from 'react-i18next'
import { Link, useParams } from 'react-router'
import { isApiError } from '@/api/client'
import type { Workspace } from '@/api/hooks'
import { FormAlert } from '@/components/FormAlert'
import { LoadError } from '@/components/LoadError'
import { Button } from '@/components/ui/Button'
import { Skeleton } from '@/components/ui/Skeleton'
import { NotFoundPage } from '@/features/shell/NotFoundPage'
import { formatNumber } from '@/lib/format'
import { paths } from '@/lib/paths'
import { useCancelSlack, useConfirmSlack, useSlackImport } from './api'
import type { SlackImport } from './api'
import { Frame } from './Frame'
import { slackPaths } from './paths'
import { RemoveButton } from './PastImports'
import { Review } from './Review'
import { slackErrorMessage, stopReason } from './words'

/** /w/:workspace/slack-import/:importId: what to choose, how far it is, or how it ended. */
export function RunPage() {
  const { t } = useTranslation('slackImport')
  const { importId } = useParams()
  const query = useSlackImport(importId!)
  if (isApiError(query.error, 404)) return <NotFoundPage />
  const row = query.data
  return (
    <Frame
      title={row ? t(`run.${row.state}`) : t('title')}
      lead={row?.state === 'analyzed' ? t('review.lead') : row?.file_name}
    >
      {(workspace) =>
        row ? (
          <Step row={row} workspace={workspace} />
        ) : query.isError ? (
          <LoadError error={query.error} onRetry={() => void query.refetch()} />
        ) : (
          <Waiting />
        )
      }
    </Frame>
  )
}

function Step({ row, workspace }: { row: SlackImport; workspace: Workspace }) {
  const { t } = useTranslation('slackImport')
  switch (row.state) {
    case 'analyzing':
      return <Waiting text={t('run.readingHelp')} />
    case 'analyzed':
      return row.analysis ? (
        <Review row={row} analysis={row.analysis} workspace={workspace} />
      ) : (
        <Waiting />
      )
    case 'running':
      return <Running row={row} workspace={workspace} />
    case 'done':
      return <Done row={row} workspace={workspace} />
    case 'failed':
      return <Failed row={row} workspace={workspace} />
    case 'remove_failed':
      return (
        <div className="grid gap-6">
          <FormAlert>{t('failed.removal')}</FormAlert>
          <div>
            <RemoveButton workspaceId={workspace.id} importId={row.id} />
          </div>
        </div>
      )
    case 'removing':
      return <Waiting text={t('run.removingHelp')} />
    default:
      return <Again workspace={workspace} />
  }
}

function Waiting({ text }: { text?: string }) {
  const { t } = useTranslation()
  return (
    <div aria-busy className="grid gap-4">
      <p role="status" className={text ? 'text-fg-muted' : 'sr-only'}>
        {text ?? t('ui.loading')}
      </p>
      <Skeleton className="w-2/3" />
      <Skeleton className="w-1/2" />
    </div>
  )
}

function Again({ workspace }: { workspace: Workspace }) {
  const { t } = useTranslation('slackImport')
  return (
    <Button asChild>
      <Link to={slackPaths.start(workspace.slug)}>{t('again')}</Link>
    </Button>
  )
}

function Running({ row, workspace }: { row: SlackImport; workspace: Workspace }) {
  const { t, i18n } = useTranslation('slackImport')
  const { done, total } = row.progress ?? { done: 0, total: 0 }
  const percent = total ? Math.min(100, Math.round((done / total) * 100)) : 0
  return (
    <div className="grid gap-6">
      <div className="grid gap-2">
        <div
          role="progressbar"
          aria-label={t('run.running')}
          aria-valuemin={0}
          aria-valuemax={100}
          aria-valuenow={percent}
          className="h-1.5 overflow-hidden rounded-full bg-muted"
        >
          <div
            className="h-full rounded-full bg-secondary transition-[width] duration-(--duration-base) ease-out motion-reduce:transition-none"
            style={{ width: `${percent}%` }}
          />
        </div>
        <p className="text-sm text-fg-muted tabular-nums">
          {total
            ? t('run.count', {
                done: formatNumber(done, i18n.language),
                total: formatNumber(total, i18n.language),
              })
            : t('run.starting')}
        </p>
      </div>
      <p className="max-w-(--measure) text-fg-muted">{t('run.leave')}</p>
      <div>
        <RemoveButton workspaceId={workspace.id} importId={row.id} />
      </div>
    </div>
  )
}

function Done({ row, workspace }: { row: SlackImport; workspace: Workspace }) {
  const { t, i18n } = useTranslation('slackImport')
  const number = (value: number) => formatNumber(value, i18n.language)
  const chosen = row.analysis?.channels.filter((channel) => channel.place) ?? []
  // What the reader was not in has no name to list: it is counted.
  const others = (['private', 'nobody', 'changed'] as const).flatMap((end) => {
    const count = chosen.filter(
      (channel) => channel.name === null && (channel.skipped ?? 'private') === end,
    ).length
    return count ? [t(`done.others.${end}`, { count })] : []
  })
  return (
    <div className="grid gap-8">
      <p className="max-w-(--measure) text-md">
        {t('done.messages', {
          count: row.report.messages,
          formatted: number(row.report.messages),
        })}{' '}
        {row.report.files
          ? t('done.files', { count: row.report.files, formatted: number(row.report.files) })
          : null}{' '}
        {row.report.files_missing
          ? t('done.filesMissing', {
              count: row.report.files_missing,
              formatted: number(row.report.files_missing),
            })
          : null}
      </p>
      <ul className="divide-y divide-border border-y border-border">
        {chosen
          .filter((channel) => channel.name !== null)
          .map((channel) => (
            <li key={channel.id} className="flex flex-wrap items-baseline gap-x-3 gap-y-0.5 py-2.5">
              <span className="min-w-0 flex-1 font-medium wrap-anywhere">
                {channel.conversation_id ? (
                  <Link
                    to={paths.conversation(workspace.slug, channel.conversation_id)}
                    className="rounded-xs hover:text-secondary-text focus-visible:shadow-focus focus-visible:outline-none"
                  >
                    {channel.name}
                  </Link>
                ) : (
                  channel.name
                )}
              </span>
              <span className="text-sm text-fg-muted">
                {channel.skipped
                  ? t(`done.skipped.${channel.skipped}`)
                  : t('review.messages', {
                      count: channel.messages,
                      formatted: number(channel.messages),
                    })}
              </span>
            </li>
          ))}
        {others.map((line) => (
          <li key={line} className="py-2.5 text-sm text-fg-muted">
            {line}
          </li>
        ))}
      </ul>
      <div className="flex flex-wrap items-center gap-2">
        <Again workspace={workspace} />
        <RemoveButton workspaceId={workspace.id} importId={row.id} />
      </div>
    </div>
  )
}

function Failed({ row, workspace }: { row: SlackImport; workspace: Workspace }) {
  const { t } = useTranslation('slackImport')
  const resume = useConfirmSlack(row.id)
  const cancel = useCancelSlack(row.id)
  const problem = resume.error ?? cancel.error
  return (
    <div className="grid gap-6">
      <FormAlert>{problem ? slackErrorMessage(problem) : stopReason(row.error, t)}</FormAlert>
      {row.can_remove ? (
        <p className="max-w-(--measure) text-fg-muted">{t('failed.kept')}</p>
      ) : null}
      <div className="flex flex-wrap items-center gap-2">
        {row.can_resume ? (
          <Button variant="primary" loading={resume.isPending} onClick={() => resume.mutate()}>
            {t('failed.resume')}
          </Button>
        ) : null}
        <Again workspace={workspace} />
        {row.can_remove ? (
          <RemoveButton workspaceId={workspace.id} importId={row.id} />
        ) : (
          <Button variant="ghost" loading={cancel.isPending} onClick={() => cancel.mutate()}>
            {t('failed.discard')}
          </Button>
        )}
      </div>
    </div>
  )
}
