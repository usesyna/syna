import { useEffect, useRef } from 'react'
import { useTranslation } from 'react-i18next'
import { useInstanceStatus } from '@/features/admin/api'
import { issuesOf } from '@/features/admin/status'
import { useNow } from '@/features/sources/parts'
import { formatRelative } from '@/lib/format'
import { usePageState } from '../lines/context'
import { Advanced, OutsideSearch, Section } from '../lines/Line'
import { SettingsPage } from '../lines/SettingsPage'
import { LineFailed, useAccessTo } from './pieces'
import { ChecksLines } from './status/ChecksLines'
import { ServerCostLine } from './status/ServerCostLine'
import { ServerLogLine } from './status/ServerLogLine'
import { DatabaseLine, DiskLine, FailedJobsLine, QueueLine, WorkerLine } from './status/StatusLines'

/** How the server is doing: what needs a look carries a dot on its own line. */
export default function ServerStatusPage() {
  return (
    <SettingsPage page="server.status">
      <StatusLines />
    </SettingsPage>
  )
}

const STATUS_LINES = [
  'server.failedJobs',
  'server.worker',
  'server.queue',
  'server.database',
  'server.disk',
] as const

function StatusLines() {
  const query = useInstanceStatus()
  // Figures of before the role was lost are not shown.
  const status = query.refused ? undefined : query.data
  useOpenFailedJobs(status ? status.failed_jobs.length > 0 : undefined)
  const wrong = status
    ? issuesOf(status).flatMap((issue) => (issue.kind === 'section' ? [issue.name] : []))
    : []
  return (
    <>
      <OutsideSearch>
        <Checked query={query} known={Boolean(status)} />
      </OutsideSearch>
      <Section>
        {query.isError && !status ? (
          <StatusFailed query={query} />
        ) : (
          <>
            <FailedJobsLine status={status} />
            <WorkerLine status={status} />
            <QueueLine status={status} />
            <DatabaseLine status={status} />
            <DiskLine status={status} />
          </>
        )}
        <ServerCostLine />
        {status ? <ChecksLines status={status} names={wrong} /> : null}
      </Section>
      <Advanced>
        <ServerLogLine />
        {status ? (
          <ChecksLines
            status={status}
            names={Object.keys(status.sections).filter((name) => !wrong.includes(name))}
          />
        ) : null}
      </Advanced>
    </>
  )
}

/** One check answers for all these lines: its failure is said once, for the first one shown. */
function StatusFailed({ query }: { query: { error: unknown; refetch: () => unknown } }) {
  const { found } = usePageState()
  const first = STATUS_LINES.find((id) => !found || found.has(id))
  return first ? <LineFailed id={first} query={query} /> : null
}

/** Failed jobs are the reason to come here: their line is open when there are some. */
function useOpenFailedJobs(some: boolean | undefined) {
  const { open, setOpen, asked, found } = usePageState()
  const access = useAccessTo('server.failedJobs')
  const looked = useRef(false)
  useEffect(() => {
    if (some === undefined || looked.current) return
    // Only when the page opens: a job that fails later does not move what one is reading.
    looked.current = true
    if (some && !open && !asked && !found && access !== 'hidden') setOpen('server.failedJobs')
  }, [some, open, asked, found, access, setOpen])
}

function Checked({
  query,
  known,
}: {
  query: ReturnType<typeof useInstanceStatus>
  known: boolean
}) {
  const { t, i18n } = useTranslation('settings')
  const now = useNow()
  const at = query.dataUpdatedAt
  const fresh = now - at < 45_000
  return (
    <div className="-mt-5 mb-7 text-sm text-fg-muted">
      <p className="flex min-h-7 flex-wrap items-center gap-x-2">
        <span role="status">
          {query.isFetching
            ? t('serverStatus.check.checking')
            : known
              ? fresh
                ? t('serverStatus.check.now')
                : t('serverStatus.check.at', {
                    when: formatRelative(new Date(at).toISOString(), i18n.language, now),
                  })
              : null}
        </span>
        <button
          type="button"
          disabled={query.isFetching}
          onClick={() => void query.refetch()}
          className="min-h-7 cursor-pointer rounded-xs font-semibold text-secondary-text underline-offset-3 hover:underline disabled:cursor-default disabled:opacity-60 max-[760px]:min-h-11"
        >
          {t('serverStatus.check.again')}
        </button>
      </p>
      {query.isError && known ? (
        <p role="alert" className="text-warning-text">
          {t('serverStatus.check.failed')}
        </p>
      ) : null}
    </div>
  )
}
