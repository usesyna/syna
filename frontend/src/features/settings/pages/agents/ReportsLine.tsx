import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { api, unwrap } from '@/api/client'
import { errorMessage } from '@/api/errors'
import { LoadError } from '@/components/LoadError'
import { Button } from '@/components/ui/Button'
import { Select } from '@/components/ui/Input'
import { Skeleton } from '@/components/ui/Skeleton'
import { adminKeys, useMcpFeedback } from '@/features/admin/api'
import type { FeedbackKind, McpFeedback } from '@/features/admin/api'
import { formatNumber, formatRelative } from '@/lib/format'
import { useToast } from '@/lib/toast'
import { Help } from '../../lines/controls'
import { Line } from '../../lines/Line'
import { Item, Items, LineFailed, touch, useAccessTo } from '../pieces'

const KINDS: FeedbackKind[] = ['missing_tool', 'bug', 'unclear_instructions', 'other']
const STATES = ['open', 'done', 'all'] as const
type State = (typeof STATES)[number]

/** What assistants reported about the tools they were given. */
export function ReportsLine() {
  return useAccessTo('server.reports') === 'hidden' ? null : <Reports />
}

function Reports() {
  const { t, i18n } = useTranslation('settings')
  const open = useMcpFeedback(undefined, false)
  if (open.isError && !open.data) return <LineFailed id="server.reports" query={open} />
  const count = open.data?.pages[0]?.total
  return (
    <Line
      id="server.reports"
      value={
        count === undefined
          ? undefined
          : count
            ? t('serverAgents.reports.value', {
                count,
                formatted: formatNumber(count, i18n.language),
              })
            : t('serverAgents.reports.none')
      }
    >
      <ReportList />
    </Line>
  )
}

function ReportList() {
  const { t } = useTranslation('settings')
  const queryClient = useQueryClient()
  const notify = useToast()
  const [state, setState] = useState<State>('open')
  const [kind, setKind] = useState<FeedbackKind | ''>('')
  const feedback = useMcpFeedback(kind || undefined, state === 'all' ? undefined : state === 'done')
  const update = useMutation({
    mutationFn: ({ report, done }: { report: McpFeedback; done: boolean }) =>
      unwrap(
        api.PATCH('/api/v1/instance/mcp-feedback/{feedback_id}', {
          params: { path: { feedback_id: report.id } },
          body: { done },
        }),
      ),
    onSuccess: async (_, { done }) => {
      await queryClient.invalidateQueries({ queryKey: adminKeys.allFeedback })
      notify({ title: t(done ? 'serverAgents.reports.closed' : 'serverAgents.reports.reopened') })
    },
    onError: (error) => notify({ tone: 'error', title: errorMessage(error) }),
  })
  // A report sent while pages were read can push one already shown into the next page.
  const reports = [
    ...new Map(
      (feedback.data?.pages ?? []).flatMap((page) => page.items).map((item) => [item.id, item]),
    ).values(),
  ]
  return (
    <div className="grid gap-2">
      <div className="flex flex-wrap gap-2">
        <Select
          aria-label={t('serverAgents.reports.which')}
          className="w-auto max-[760px]:[&_select]:h-11"
          value={state}
          onChange={(event) => setState(event.target.value as State)}
        >
          {STATES.map((value) => (
            <option key={value} value={value}>
              {t(`serverAgents.reports.states.${value}`)}
            </option>
          ))}
        </Select>
        <Select
          aria-label={t('serverAgents.reports.kind')}
          className="w-auto max-[760px]:[&_select]:h-11"
          value={kind}
          onChange={(event) => setKind(event.target.value as FeedbackKind | '')}
        >
          <option value="">{t('serverAgents.reports.anyKind')}</option>
          {KINDS.map((value) => (
            <option key={value} value={value}>
              {t(`serverAgents.reports.kinds.${value}`)}
            </option>
          ))}
        </Select>
      </div>
      {feedback.isPending ? (
        <Skeleton className="h-24" />
      ) : feedback.isError ? (
        <LoadError
          error={feedback.error}
          onRetry={() => void feedback.refetch()}
          className="p-0 sm:p-0"
        />
      ) : reports.length ? (
        <Items>
          {reports.map((report) => (
            <Report
              key={report.id}
              report={report}
              pending={update.isPending && update.variables.report.id === report.id}
              onToggle={() => update.mutate({ report, done: !report.done })}
            />
          ))}
        </Items>
      ) : (
        <Help className="py-2">
          {t(
            state === 'open' && !kind
              ? 'serverAgents.reports.empty'
              : 'serverAgents.reports.noMatch',
          )}
        </Help>
      )}
      {feedback.hasNextPage ? (
        <Button
          size="sm"
          className={`justify-self-start ${touch}`}
          loading={feedback.isFetchingNextPage}
          onClick={() => void feedback.fetchNextPage()}
        >
          {t('serverAgents.reports.more')}
        </Button>
      ) : null}
    </div>
  )
}

/** An assistant wrote the texts of a report: they are shown as plain text, never as markup. */
function Report({
  report,
  pending,
  onToggle,
}: {
  report: McpFeedback
  pending: boolean
  onToggle: () => void
}) {
  const { t, i18n } = useTranslation('settings')
  const who = {
    app: report.client_name ?? t('serverAgents.reports.unknownApp'),
    when: formatRelative(report.created_at, i18n.language),
  }
  const about = [
    `${t(`serverAgents.reports.kinds.${report.kind}`)}.`,
    report.attempt
      ? t('serverAgents.reports.attempt', { attempt: report.attempt.trim().replace(/\.$/, '') })
      : null,
    report.user_name
      ? t('serverAgents.reports.from', { ...who, name: report.user_name })
      : t('serverAgents.reports.fromRemoved', who),
    report.done_at
      ? t('serverAgents.reports.closedAt', {
          when: formatRelative(report.done_at, i18n.language),
        })
      : null,
  ]
  return (
    <Item
      title={<span className="whitespace-pre-wrap">{report.description}</span>}
      sub={
        <>
          <span className="block">{about.filter(Boolean).join(' ')}</span>
          {report.tool || report.token_id ? (
            <span className="block font-mono text-xs text-fg-subtle">
              {[
                report.tool,
                report.token_id
                  ? t('serverAgents.reports.key', { key: report.token_id.slice(0, 8) })
                  : null,
              ]
                .filter(Boolean)
                .join(', ')}
            </span>
          ) : null}
        </>
      }
      end={
        <Button
          size="sm"
          variant="ghost"
          className={touch}
          loading={pending}
          aria-label={t(
            report.done ? 'serverAgents.reports.reopenNamed' : 'serverAgents.reports.doneNamed',
            { text: report.description.slice(0, 60) },
          )}
          onClick={onToggle}
        >
          {t(report.done ? 'serverAgents.reports.reopen' : 'serverAgents.reports.done')}
        </Button>
      }
    />
  )
}
