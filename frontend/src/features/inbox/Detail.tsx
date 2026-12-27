import { useIsMutating, useMutation, useQueryClient } from '@tanstack/react-query'
import { ArrowUpRight, FileText, Hash, Mail, Send } from 'lucide-react'
import { useRef } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { errorMessage } from '@/api/errors'
import { levelName } from '@/components/LevelTag'
import { ListLoading } from '@/components/ListLoading'
import { LoadError } from '@/components/LoadError'
import { Avatar } from '@/components/ui/Avatar'
import { AutoExtractedBadge } from '@/components/ui/Badge'
import { Button } from '@/components/ui/Button'
import { Textarea } from '@/components/ui/Input'
import { RequestCard } from '@/features/accessRequests/RequestCard'
import { ReportCard } from '@/features/reports/ReportCard'
import { useReply } from '@/features/comments/api'
import { linkify } from '@/features/comments/body'
import { postMessage, conversationKeys } from '@/features/conversations/api'
import { dueDay } from '@/features/home/feed'
import { WorkspaceMark } from '@/features/home/WorkspaceMark'
import { useShortcuts } from '@/features/memories/keys'
import type { useMemoryItem } from '@/features/memories/api'
import { useWorkspaceLabel } from '@/features/shell/workspaceLabel'
import { formatDate, formatDateTime, formatRelative } from '@/lib/format'
import { paths } from '@/lib/paths'
import { useToast } from '@/lib/toast'
import type { Entry } from './feed'

function Fact({
  entry,
  query,
}: {
  entry: Entry & { kind: 'review' }
  query: ReturnType<typeof useMemoryItem>
}) {
  const { t } = useTranslation('inbox')
  const { t: common } = useTranslation()
  const label = useWorkspaceLabel()
  if (query.isError) return <LoadError error={query.error} onRetry={() => void query.refetch()} />
  if (!query.data) return <ListLoading rows={2} />
  const fact = query.data
  if (fact.evidence.some((e) => e.state !== 'available')) return null
  return (
    <>
      <div className="mt-5 grid items-start gap-4 xl:grid-cols-2">
        <div>
          <h3 className="text-xs font-semibold text-fg-muted">{t('fact')}</h3>
          <p className="my-2 whitespace-pre-wrap break-words">{fact.body || fact.title}</p>
          {fact.origin === 'auto' && <AutoExtractedBadge />}
        </div>
        {fact.evidence.map((source) => (
          <div
            key={source.id}
            className="space-y-2 rounded-md border border-border bg-subtle p-4 text-sm"
          >
            <h3 className="text-xs font-semibold text-fg-muted">{t('evidence')}</h3>
            <strong>{source.title}</strong>
            <blockquote className="whitespace-pre-wrap break-words">{source.excerpt}</blockquote>
            {source.changed && <p className="text-warning-text">{t('changed')}</p>}
            {source.id && (
              <Link
                className="touch-area inline-flex items-center gap-1 text-secondary-text hover:underline"
                to={paths.memory(entry.workspace.slug, source.id)}
              >
                <ArrowUpRight aria-hidden className="size-4" />
                {t('openSource')}
              </Link>
            )}
          </div>
        ))}
      </div>
      <p className="mt-4 text-sm text-fg-muted">
        {t('destination', {
          place: [label(entry.workspace), entry.fact.project].join(' / '),
          level: levelName({ rank: fact.level_rank, name: entry.fact.level }, common),
        })}
      </p>
    </>
  )
}

function Publication({ entry }: { entry: Entry & { kind: 'approval' } }) {
  const { t, i18n } = useTranslation('inbox')
  const draft = entry.publication
  const Place = draft.target === 'channel' ? Hash : FileText
  return (
    <>
      <p className="mt-2 text-sm text-fg-muted">
        {draft.rule_name === null
          ? t('approval.redacted.lead')
          : t('approval.lead', { rule: draft.rule_name })}
      </p>
      <section className="mt-5 space-y-2 rounded-md border border-border bg-subtle p-4 text-sm">
        <h3 className="text-xs font-semibold text-fg-muted">{t('approval.draft')}</h3>
        <strong className="block">{draft.title ?? t('approval.redacted.title')}</strong>
        {draft.withheld ? (
          <p className="text-warning-text">{t('approval.withheld')}</p>
        ) : (
          <ul className="list-disc space-y-1 pl-5">
            {draft.statements.map((statement, index) => (
              <li key={index} className="whitespace-pre-wrap break-words">
                {statement.text}
              </li>
            ))}
          </ul>
        )}
      </section>
      <dl className="mt-5 grid grid-cols-[auto_1fr] gap-x-5 gap-y-2 text-sm">
        <dt className="text-fg-muted">{t('approval.destination')}</dt>
        <dd className="flex min-w-0 items-center gap-1">
          <Place aria-hidden className="size-4 shrink-0 text-fg-muted" />
          {draft.destination ?? t(`approval.hidden.${draft.target}`)}
        </dd>
        <dt className="text-fg-muted">{t('approval.approver')}</dt>
        <dd className="flex items-center gap-2">
          <Avatar name={draft.approver} userId={draft.approver_id} size="sm" decorative />
          {draft.approver}
        </dd>
        <dt className="text-fg-muted">{t('approval.deadline')}</dt>
        <dd>
          {formatDateTime(draft.expires_at, i18n.language)}
          <span className="text-fg-muted">
            {' · '}
            {formatRelative(draft.expires_at, i18n.language)}
          </span>
        </dd>
      </dl>
      <p className="mt-4 text-sm text-fg-muted">{t(`approval.effect.${draft.target}`)}</p>
    </>
  )
}

function Reply({
  entry,
  body,
  setBody,
}: {
  entry: Entry & { kind: 'people' }
  body: string
  setBody: (body: string) => void
}) {
  const { t } = useTranslation('inbox')
  const notify = useToast()
  const client = useQueryClient()
  const field = useRef<HTMLTextAreaElement>(null)
  useShortcuts({ r: () => field.current?.focus() })
  const label = useWorkspaceLabel()
  const n = entry.notice
  const reply = useReply(n.source.id)
  const mutationKey = ['inbox', 'reply', entry.id]
  const pending = useIsMutating({ mutationKey, exact: true }) > 0
  const send = useMutation({
    mutationKey,
    mutationFn: async () => {
      if (n.source.type === 'conversation') {
        await postMessage(n.source.id, {
          body: body.trim(),
          thread_root_id: n.thread_id ?? n.target.id,
        })
        void client.invalidateQueries({ queryKey: conversationKeys.all })
      } else if (n.thread_id) {
        await reply.mutateAsync({ threadId: n.thread_id, body: linkify(body.trim()) })
      }
    },
    onSuccess: () => {
      setBody('')
      notify({ title: t('sent') })
    },
    onError: (error) =>
      notify({ tone: 'error', title: t('failed'), description: errorMessage(error) }),
  })
  return (
    <div className="mt-5 space-y-4">
      {n.actor && (
        <p className="flex items-center gap-2 text-sm font-semibold">
          <Avatar name={n.actor} userId={n.actor_id} size="sm" decorative />
          {n.actor}
        </p>
      )}
      {n.excerpt && (
        <blockquote className="whitespace-pre-wrap break-words text-fg-muted">
          {n.excerpt}
        </blockquote>
      )}
      <form
        onSubmit={(e) => {
          e.preventDefault()
          if (body.trim() && !pending) send.mutate()
        }}
        className="space-y-2 rounded-md border border-border p-2 shadow-sm"
      >
        <Textarea
          ref={field}
          aria-label={t('reply')}
          placeholder={n.actor ? t('replyTo', { name: n.actor }) : t('reply')}
          className="border-transparent shadow-none"
          rows={2}
          value={body}
          disabled={pending}
          onChange={(e) => setBody(e.target.value)}
        />
        <div className="flex items-center justify-between gap-2">
          <span className="flex items-center gap-1 text-xs text-fg-muted">
            <WorkspaceMark workspace={entry.workspace} />
            {t('replyIn', { workspace: label(entry.workspace) })}
          </span>
          <Button size="sm" variant="primary" type="submit" disabled={!body.trim() || pending}>
            <Send aria-hidden />
            {t('reply')}
          </Button>
        </div>
      </form>
    </div>
  )
}

export function Detail({
  entry,
  title,
  replyBody,
  setReplyBody,
  factQuery,
  children,
}: {
  entry: Entry
  title: string
  replyBody: string
  setReplyBody: (body: string) => void
  factQuery: ReturnType<typeof useMemoryItem>
  children: React.ReactNode
}) {
  const { t, i18n } = useTranslation('inbox')
  const label = useWorkspaceLabel()
  const day = entry.kind === 'task' && dueDay(entry.row)
  const reminder =
    entry.kind === 'people' && entry.notice.kind === 'message_reminder' ? entry.notice : null
  const asked =
    entry.kind === 'people' && entry.notice.kind === 'access_requested' ? entry.notice : null
  const reported =
    entry.kind === 'people' && entry.notice.kind === 'content_reported' ? entry.notice : null
  const checking =
    entry.kind === 'people' && ['access_review', 'access_review_ended'].includes(entry.notice.kind)
  return (
    <article className="max-w-3xl break-words p-4 sm:p-8">
      <p className="flex flex-wrap items-center gap-1 text-xs text-fg-muted">
        <WorkspaceMark workspace={entry.workspace} />
        {[label(entry.workspace), entry.place, formatRelative(entry.at, i18n.language)]
          .filter(Boolean)
          .join(' · ')}
      </p>
      <h2 className="mt-2 text-balance font-display text-2xl font-semibold">
        {entry.kind === 'review'
          ? t('tabs.review')
          : entry.kind === 'approval'
            ? t('approval.heading')
            : title}
      </h2>
      {entry.kind === 'review' && <Fact entry={entry} query={factQuery} />}
      {entry.kind === 'approval' && <Publication entry={entry} />}
      {reminder?.excerpt && (
        <blockquote className="mt-5 whitespace-pre-wrap break-words text-fg-muted">
          {reminder.excerpt}
        </blockquote>
      )}
      {asked && (
        <div className="mt-5">
          <RequestCard id={asked.source.id} workspace={entry.workspace} />
        </div>
      )}
      {reported && (
        <div className="mt-5">
          <ReportCard id={reported.source.id} />
        </div>
      )}
      {entry.kind === 'people' && !reminder && !asked && !reported && !checking && (
        <Reply entry={entry} body={replyBody} setBody={setReplyBody} />
      )}
      {entry.kind === 'task' && (
        <dl className="mt-5 grid grid-cols-[auto_1fr] gap-x-5 gap-y-2 text-sm">
          <dt className="text-fg-muted">{t('database')}</dt>
          <dd>{entry.row.database_title}</dd>
          <dt className="text-fg-muted">{t('due')}</dt>
          <dd>{day && formatDate(day + 'T12:00:00', i18n.language)}</dd>
        </dl>
      )}
      {entry.kind === 'file' && (
        <div className="mt-5 space-y-2 rounded-md bg-subtle p-4 text-sm">
          <p className="font-semibold">{t('personalCapture')}</p>
          {entry.capture.sender && (
            <p className="flex min-w-0 items-center gap-1 text-fg-muted">
              <Mail aria-hidden className="size-3.5 shrink-0" />
              <span className="truncate">
                {t('captureSender', { sender: entry.capture.sender })}
              </span>
            </p>
          )}
          <p className="whitespace-pre-wrap">{entry.capture.excerpt}</p>
          <p className="whitespace-pre-wrap">{entry.capture.note}</p>
          {entry.capture.url && (
            <a
              className="text-secondary-text underline"
              href={entry.capture.url}
              target="_blank"
              rel="noreferrer"
            >
              {entry.capture.url}
            </a>
          )}
        </div>
      )}
      <div className="mt-5 flex flex-wrap gap-2 border-t border-border pt-4">
        {children}
        {entry.href && (
          <Button asChild size="sm" variant="ghost">
            <Link
              data-navigation-intent
              to={entry.href}
              state={reminder ? { reminderId: reminder.id } : undefined}
            >
              {t(reminder ? 'openMessage' : 'open')}
              <ArrowUpRight aria-hidden />
            </Link>
          </Button>
        )}
      </div>
    </article>
  )
}
