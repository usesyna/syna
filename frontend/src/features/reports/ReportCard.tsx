import { ArrowUpRight } from 'lucide-react'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { isApiError } from '@/api/client'
import { errorMessage } from '@/api/errors'
import { ConfirmDialog } from '@/components/ConfirmDialog'
import { FormAlert } from '@/components/FormAlert'
import { ListLoading } from '@/components/ListLoading'
import { LoadError } from '@/components/LoadError'
import { Avatar } from '@/components/ui/Avatar'
import { Button } from '@/components/ui/Button'
import { formatDateTime } from '@/lib/format'
import { useToast } from '@/lib/toast'
import { useCloseReport, useReport } from './api'
import type { Report } from './api'

/** What somebody reported, for who manages the workspace, and what to do about it. */
export function ReportCard({ id }: { id: string }) {
  const { t } = useTranslation('reports')
  const report = useReport(id)
  if (report.isPending) return <ListLoading rows={2} />
  if (isApiError(report.error, 404)) return <p className="text-fg-muted">{t('card.closed')}</p>
  if (report.isError)
    return <LoadError error={report.error} onRetry={() => void report.refetch()} />
  return <Open key={id} report={report.data} />
}

function Person({ person }: { person: Report['reporter'] }) {
  const { t } = useTranslation('reports')
  const name = person?.name ?? t('card.someone')
  return (
    <span className="flex min-w-0 items-center gap-2">
      <Avatar name={name} userId={person?.user_id} size="sm" decorative />
      <span className="min-w-0 truncate">{name}</span>
    </span>
  )
}

function Open({ report }: { report: Report }) {
  const { t, i18n } = useTranslation('reports')
  const notify = useToast()
  const close = useCloseReport(report)
  const [asking, setAsking] = useState(false)
  const [done, setDone] = useState<string | null>(null)
  const { kind, copied } = report
  const person = kind === 'person'

  if (done) return <p role="status">{done}</p>

  function end(remove: boolean) {
    close.mutate(
      { remove },
      {
        onSuccess: () => {
          const said = t(remove ? 'card.removed' : 'card.dealt')
          setAsking(false)
          setDone(said)
          notify({ title: said })
        },
      },
    )
  }

  return (
    <div className="grid gap-5">
      <dl className="grid grid-cols-[auto_minmax(0,1fr)] items-center gap-x-5 gap-y-2.5 text-sm">
        <dt className="text-fg-muted">{t('card.from')}</dt>
        <dd>
          <Person person={report.reporter} />
        </dd>
        {report.reported || kind !== 'message' ? (
          <>
            <dt className="text-fg-muted">{t(person ? 'card.person' : 'card.about')}</dt>
            <dd>
              <Person person={report.reported} />
            </dd>
          </>
        ) : null}
        <dt className="text-fg-muted">{t('card.reason')}</dt>
        <dd className="font-semibold">{t(`reasons.${report.reason}`)}</dd>
        {report.place ? (
          <>
            <dt className="text-fg-muted">{t('card.where')}</dt>
            <dd className="min-w-0 truncate">{`${kind === 'message' ? '#' : ''}${report.place}`}</dd>
          </>
        ) : null}
        {report.note ? (
          <>
            <dt className="self-start text-fg-muted">{t('card.note')}</dt>
            <dd className="whitespace-pre-wrap wrap-anywhere">{report.note}</dd>
          </>
        ) : null}
      </dl>
      {copied ? (
        <figure className="grid gap-2 rounded-md border border-border bg-subtle p-4 text-sm">
          <figcaption className="text-xs text-fg-muted">
            {t('card.sentCopy', { name: report.reporter?.name ?? t('card.someone') })}
            {' · '}
            {formatDateTime(copied.written_at, i18n.language)}
          </figcaption>
          {copied.text ? (
            <blockquote className="whitespace-pre-wrap wrap-anywhere">{copied.text}</blockquote>
          ) : null}
          {copied.files ? (
            <p className="text-fg-muted">{t('card.files', { count: copied.files })}</p>
          ) : null}
          {report.path ? null : <p className="text-fg-muted">{t('card.unread')}</p>}
        </figure>
      ) : null}
      {report.is_gone ? <p className="text-sm text-fg-muted">{t('card.gone')}</p> : null}
      {close.isError && !asking ? <FormAlert>{errorMessage(close.error)}</FormAlert> : null}
      <div className="grid gap-2.5">
        <div className="flex flex-wrap gap-2">
          <Button variant="primary" loading={close.isPending && !asking} onClick={() => end(false)}>
            {t('card.done')}
          </Button>
          {report.can_remove && !report.is_gone && kind !== 'person' ? (
            <Button variant="destructive" onClick={() => setAsking(true)}>
              {t(`card.remove.${kind}`)}
            </Button>
          ) : null}
          {report.path && !report.is_gone ? (
            <Button asChild variant="ghost">
              <Link to={report.path}>
                {t(`card.open.${kind}`)}
                <ArrowUpRight aria-hidden />
              </Link>
            </Button>
          ) : null}
        </div>
        <p className="text-sm text-fg-subtle">{t('card.effect')}</p>
      </div>
      {asking && kind !== 'person' ? (
        <ConfirmDialog
          open
          onOpenChange={setAsking}
          title={t(`card.removeTitle.${kind}`)}
          confirmLabel={t(`card.remove.${kind}`)}
          destructive
          pending={close.isPending}
          error={close.error}
          onConfirm={() => end(true)}
        >
          <p>{t(`card.removeBody.${kind}`)}</p>
        </ConfirmDialog>
      ) : null}
    </div>
  )
}
