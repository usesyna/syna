import { useMutation, useQueryClient } from '@tanstack/react-query'
import { Check, Undo2 } from 'lucide-react'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { api, unwrap } from '@/api/client'
import { ListLoading } from '@/components/ListLoading'
import { LoadError } from '@/components/LoadError'
import { StackedField, StackedItem, StackedList } from '@/components/StackedList'
import { Badge } from '@/components/ui/Badge'
import { Button } from '@/components/ui/Button'
import { EmptyState } from '@/components/ui/EmptyState'
import { FormField } from '@/components/ui/FormField'
import { Select } from '@/components/ui/Input'
import { SegmentedControl } from '@/components/ui/SegmentedControl'
import { iconSm } from '@/components/ui/icon'
import { formatDateTime, formatRelative } from '@/lib/format'
import { useToast } from '@/lib/toast'
import { AdminPage } from './AdminPage'
import { adminKeys, useMcpFeedback } from './api'
import type { FeedbackKind, McpFeedback } from './api'

const KINDS: FeedbackKind[] = ['missing_tool', 'bug', 'unclear_instructions', 'other']
const STATES = ['open', 'done', 'all'] as const
type State = (typeof STATES)[number]

const KIND_TONES = {
  missing_tool: 'info',
  bug: 'warning',
  unclear_instructions: 'neutral',
  other: 'neutral',
} as const

/** What agents reported with `give_feedback`, for whoever runs the server. */
export function FeedbackPage() {
  const { t } = useTranslation('admin')
  const queryClient = useQueryClient()
  const notify = useToast()
  const [kind, setKind] = useState<FeedbackKind | ''>('')
  const [state, setState] = useState<State>('open')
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
      notify({ title: t(done ? 'feedback.marked' : 'feedback.reopened') })
    },
  })

  // A report sent while pages were read can push one already shown into the next page.
  const reports = [
    ...new Map(
      (feedback.data?.pages ?? []).flatMap((page) => page.items).map((item) => [item.id, item]),
    ).values(),
  ]
  return (
    <AdminPage title={t('feedback.title')} lead={t('feedback.lead')}>
      <fieldset className="mb-6 flex flex-wrap items-end gap-x-4 gap-y-3">
        <legend className="sr-only">{t('feedback.filters')}</legend>
        <FormField label={t('feedback.kind')} className="w-full sm:w-56">
          <Select
            value={kind}
            onChange={(event) => setKind(event.target.value as FeedbackKind | '')}
          >
            <option value="">{t('feedback.anyKind')}</option>
            {KINDS.map((value) => (
              <option key={value} value={value}>
                {t(`feedback.kinds.${value}`)}
              </option>
            ))}
          </Select>
        </FormField>
        <SegmentedControl
          label={t('feedback.state')}
          value={state}
          onValueChange={setState}
          options={STATES.map((value) => ({ value, label: t(`feedback.states.${value}`) }))}
          className="mb-1"
        />
      </fieldset>
      {feedback.isPending ? (
        <ListLoading rows={4} />
      ) : feedback.isError ? (
        <LoadError error={feedback.error} onRetry={feedback.refetch} className="p-0 sm:p-0" />
      ) : reports.length === 0 ? (
        <EmptyState
          titleAs="h2"
          title={t(
            kind === '' && state === 'open' ? 'feedback.emptyOpenTitle' : 'feedback.emptyTitle',
          )}
          description={t(
            kind === '' && state === 'open' ? 'feedback.emptyOpenBody' : 'feedback.emptyBody',
          )}
        />
      ) : (
        <StackedList>
          {reports.map((report) => (
            <FeedbackEntry
              key={report.id}
              report={report}
              pending={update.isPending && update.variables?.report.id === report.id}
              onToggle={() => update.mutate({ report, done: !report.done })}
            />
          ))}
        </StackedList>
      )}
      {feedback.hasNextPage ? (
        <Button
          className="mt-4"
          loading={feedback.isFetchingNextPage}
          onClick={() => void feedback.fetchNextPage()}
        >
          {t('feedback.more')}
        </Button>
      ) : null}
    </AdminPage>
  )
}

interface FeedbackEntryProps {
  report: McpFeedback
  pending?: boolean
  onToggle: () => void
}

/**
 * One report. An agent wrote every text in it, so each is rendered as plain text: React
 * escapes it, and nothing here turns it into markup, a link or an instruction.
 */
export function FeedbackEntry({ report, pending, onToggle }: FeedbackEntryProps) {
  const { t, i18n } = useTranslation('admin')
  const summary = report.description.slice(0, 60)
  return (
    <StackedItem
      title={
        <span className="flex flex-wrap items-center gap-x-2 gap-y-1">
          <Badge tone={KIND_TONES[report.kind]}>{t(`feedback.kinds.${report.kind}`)}</Badge>
          {report.tool ? (
            <code className="rounded-xs bg-muted px-1 py-0.5 font-mono text-xs break-all text-fg">
              {report.tool}
            </code>
          ) : null}
          {report.done ? <Badge tone="success">{t('feedback.states.done')}</Badge> : null}
        </span>
      }
      actions={
        <Button
          size="sm"
          loading={pending}
          aria-label={t(report.done ? 'feedback.reopenLabel' : 'feedback.markDoneLabel', {
            text: summary,
          })}
          onClick={onToggle}
        >
          {report.done ? (
            <Undo2 aria-hidden className={iconSm} />
          ) : (
            <Check aria-hidden className={iconSm} />
          )}
          {t(report.done ? 'feedback.reopen' : 'feedback.markDone')}
        </Button>
      }
    >
      <p className="text-sm break-words whitespace-pre-wrap text-fg">{report.description}</p>
      {report.attempt ? (
        <StackedField label={t('feedback.attempt')}>
          <span className="min-w-0 break-words whitespace-pre-wrap">{report.attempt}</span>
        </StackedField>
      ) : null}
      <p className="flex flex-wrap gap-x-3 gap-y-0.5 text-xs text-fg-subtle">
        <time dateTime={report.created_at} title={formatDateTime(report.created_at, i18n.language)}>
          {t('feedback.sent', { when: formatRelative(report.created_at, i18n.language) })}
        </time>
        <span>
          {t('feedback.person')}: {report.user_name ?? t('feedback.removedPerson')}
        </span>
        <span>
          {t('feedback.client')}: {report.client_name ?? t('feedback.unknownClient')}
        </span>
        <span>
          {t('feedback.token')}:{' '}
          {report.token_id ? (
            <code className="font-mono">{report.token_id.slice(0, 8)}</code>
          ) : (
            t('feedback.removedToken')
          )}
        </span>
        {report.done_at ? (
          <span>
            {t('feedback.doneAt', { when: formatRelative(report.done_at, i18n.language) })}
          </span>
        ) : null}
      </p>
    </StackedItem>
  )
}
