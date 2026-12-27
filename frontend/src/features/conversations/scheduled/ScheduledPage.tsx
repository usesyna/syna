import { useQueryClient } from '@tanstack/react-query'
import { CalendarClock, CornerDownRight, PenLine, Send, Trash2, TriangleAlert } from 'lucide-react'
import { useMemo, useState } from 'react'
import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { RESYNC } from '@/api/realtime'
import { useRealtime } from '@/api/RealtimeProvider'
import { errorMessage } from '@/api/errors'
import { ListLoading } from '@/components/ListLoading'
import { LoadError } from '@/components/LoadError'
import { Page } from '@/components/Page'
import { Button } from '@/components/ui/Button'
import { EmptyState } from '@/components/ui/EmptyState'
import { useCurrentWorkspace, usePageTitle } from '@/features/shell/WorkspaceContext'
import { cn } from '@/lib/cn'
import { formatRelative } from '@/lib/format'
import { paths } from '@/lib/paths'
import { useToast } from '@/lib/toast'
import { mentionsOf } from '../actions'
import { useConversations } from '../api'
import type { Conversation } from '../api'
import { Composer } from '../composer/Composer'
import { useDrafts, writeDraft } from '../composer/drafts'
import type { KeptDraft } from '../composer/drafts'
import { blocksToMarkdown } from '../composer/markdown'
import type { Block } from '../composer/markdown'
import { MessageBody } from '../message/MessageBody'
import { usePeopleDirectory } from '../people'
import { useConversationName } from '../pages/ListPages'
import { MessageReferencesProvider, targetsOf } from '../references'
import {
  scheduledKeys,
  useCancelScheduled,
  useSchedule,
  useScheduled,
  useSendNow,
  useUpdateScheduled,
} from './api'
import type { Scheduled } from './api'
import { ScheduleDialog } from './ScheduleDialog'
import { formatMoment } from './time'
import { useWorkspaceZone } from './useZone'

/** Reasons a scheduled message was not sent that the person cannot fix by sending it again. */
const FINAL_REASONS = new Set(['no_access', 'archived'])

/** /c/scheduled: what waits to be sent, what could not be sent and why, and what went out. */
export function ScheduledPage() {
  const { t } = useTranslation('conversations')
  const workspace = useCurrentWorkspace()
  const queryClient = useQueryClient()
  const people = usePeopleDirectory()
  const list = useScheduled(workspace.id)
  const conversations = useConversations(workspace.id)
  const nameOf = useConversationName(people)
  const { zone } = useWorkspaceZone(workspace.id)
  usePageTitle(
    { label: t('nav.title'), href: paths.conversations(workspace.slug) },
    t('scheduled.title'),
  )

  const drafts = useDrafts()
    .list(people.me)
    .filter(({ conversationId }) => conversations.data?.some((item) => item.id === conversationId))

  // A scheduled message that goes out, or fails, changes the list without anyone clicking.
  const refresh = () =>
    void queryClient.invalidateQueries({ queryKey: scheduledKeys.list(workspace.id) })
  useRealtime('message.created', refresh)
  useRealtime('notification.created', refresh)
  useRealtime(RESYNC, refresh)

  const groups = useMemo(() => {
    const items = list.data ?? []
    const byTime = (a: Scheduled, b: Scheduled) => a.send_at.localeCompare(b.send_at)
    return {
      pending: items.filter((item) => item.state === 'pending').sort(byTime),
      failed: items.filter((item) => item.state === 'failed').sort(byTime),
      sent: items
        .filter((item) => item.state === 'sent')
        .sort((a, b) => byTime(b, a))
        .slice(0, 10),
    }
  }, [list.data])

  const targets = targetsOf(
    [
      ...[...groups.pending, ...groups.failed].map((item) => item.body),
      ...drafts.map(({ draft }) => blocksToMarkdown(draft.blocks as Block[])),
    ].map((body) => ({ mentions: mentionsOf(body) })),
  )

  return (
    <Page title={t('scheduled.title')} lead={t('scheduled.lead')}>
      {list.isPending ? (
        <ListLoading rows={4} />
      ) : list.isError ? (
        <LoadError error={list.error} onRetry={() => void list.refetch()} />
      ) : list.data.length === 0 && drafts.length === 0 ? (
        <EmptyState
          title={t('scheduled.emptyTitle')}
          description={t('scheduled.emptyBody')}
          actions={
            <Button asChild>
              <Link to={paths.conversations(workspace.slug)}>{t('scheduled.emptyAction')}</Link>
            </Button>
          }
        />
      ) : (
        <MessageReferencesProvider workspace={workspace} targets={targets}>
          <div className="grid gap-10">
            {drafts.length ? (
              <Group title={t('scheduled.draftsTitle')}>
                {drafts.map((item) => (
                  <DraftRow key={item.key} item={item} name={nameOf(item.conversationId)} />
                ))}
              </Group>
            ) : null}
            {groups.failed.length ? (
              <Group title={t('scheduled.failedTitle')} tone="warning">
                {groups.failed.map((item) => (
                  <Row
                    key={item.id}
                    item={item}
                    zone={zone}
                    name={nameOf(item.conversation_id)}
                    conversation={conversations.data?.find((c) => c.id === item.conversation_id)}
                  />
                ))}
              </Group>
            ) : null}
            {groups.pending.length || !drafts.length ? (
              <Group title={t('scheduled.pendingTitle')}>
                {groups.pending.length ? (
                  groups.pending.map((item) => (
                    <Row
                      key={item.id}
                      item={item}
                      zone={zone}
                      name={nameOf(item.conversation_id)}
                      conversation={conversations.data?.find((c) => c.id === item.conversation_id)}
                    />
                  ))
                ) : (
                  <li className="py-3 text-sm text-fg-subtle">{t('scheduled.nonePending')}</li>
                )}
              </Group>
            ) : null}
            {groups.sent.length ? (
              <Group title={t('scheduled.sentTitle')}>
                {groups.sent.map((item) => (
                  <Row
                    key={item.id}
                    item={item}
                    zone={zone}
                    name={nameOf(item.conversation_id)}
                    conversation={undefined}
                  />
                ))}
              </Group>
            ) : null}
          </div>
        </MessageReferencesProvider>
      )}
    </Page>
  )
}

function Group({
  title,
  tone,
  children,
}: {
  title: string
  tone?: 'warning'
  children: ReactNode
}) {
  return (
    <section>
      <h2
        className={cn(
          'mb-1 text-sm font-semibold',
          tone === 'warning' ? 'text-warning-text' : 'text-fg-subtle',
        )}
      >
        {title}
      </h2>
      <ul className="divide-y divide-border border-y border-border">{children}</ul>
    </section>
  )
}

/** Something started and not sent: opened where it was being written, or thrown away. */
function DraftRow({ item, name }: { item: KeptDraft; name: string }) {
  const { t, i18n } = useTranslation('conversations')
  const notify = useToast()
  const people = usePeopleDirectory()
  const { savedAt, ...content } = item.draft
  const text = blocksToMarkdown(content.blocks as Block[])

  function remove() {
    writeDraft(item.key, null)
    notify({
      title: t('scheduled.draftDeleted'),
      action: { label: t('scheduled.undo'), onClick: () => writeDraft(item.key, content) },
    })
  }

  return (
    <li className="grid gap-1.5 py-3.5">
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-fg-subtle">
        <b className="text-sm font-semibold text-fg">{name}</b>
        {item.rootId ? (
          <span className="inline-flex items-center gap-1">
            <CornerDownRight aria-hidden className="size-3" />
            {t('scheduled.inThread')}
          </span>
        ) : null}
        <span>{formatRelative(new Date(savedAt).toISOString(), i18n.language)}</span>
      </div>
      {text ? (
        <MessageBody body={text} me={people.me} className="line-clamp-4 max-w-[68ch] text-sm" />
      ) : (
        <p className="text-sm text-fg-subtle italic">{t('scheduled.onlyFiles')}</p>
      )}
      <div className="-ml-2 flex flex-wrap items-center gap-1 pt-0.5">
        <Button asChild size="sm" variant="ghost">
          <Link to={paths.messageThread(item.conversationId, { reply: item.rootId ?? undefined })}>
            <PenLine aria-hidden />
            {t('scheduled.keepWriting')}
          </Link>
        </Button>
        <Button size="sm" variant="ghost" onClick={remove}>
          <Trash2 aria-hidden />
          {t('scheduled.delete')}
        </Button>
      </div>
    </li>
  )
}

function Row({
  item,
  zone,
  name,
  conversation,
}: {
  item: Scheduled
  zone: string
  name: string
  conversation: Conversation | undefined
}) {
  const { t, i18n } = useTranslation('conversations')
  const notify = useToast()
  const workspace = useCurrentWorkspace()
  const people = usePeopleDirectory()
  const { data: channels } = useConversations(workspace.id)
  const update = useUpdateScheduled(workspace.id)
  const sendNow = useSendNow(workspace.id)
  const cancel = useCancelScheduled(workspace.id)
  const recreate = useSchedule(item.conversation_id, workspace.id)
  const [editing, setEditing] = useState(false)
  const [rescheduling, setRescheduling] = useState(false)
  const at = new Date(item.send_at)
  const failed = item.state === 'failed'
  const sent = item.state === 'sent'
  const final = failed && FINAL_REASONS.has(item.failure ?? '')
  const problem = update.error ?? sendNow.error ?? cancel.error

  function remove() {
    cancel.mutate(item.id, {
      onSuccess: () =>
        notify({
          title: t('scheduled.deleted'),
          action: {
            label: t('scheduled.undo'),
            onClick: () =>
              recreate.mutate(
                {
                  body: item.body,
                  attachment_ids: item.attachment_ids,
                  broadcast: item.broadcast,
                  thread_root_id: item.thread_root_id,
                  // A time that has passed is sent a minute from now rather than refused.
                  send_at: new Date(Math.max(at.getTime(), Date.now() + 90_000)).toISOString(),
                },
                {
                  onError: (error) =>
                    notify({
                      tone: 'error',
                      title: t('scheduled.undoFailed'),
                      description: errorMessage(error),
                    }),
                },
              ),
          },
        }),
    })
  }

  function copyText() {
    void navigator.clipboard
      ?.writeText(item.body)
      .then(() => notify({ title: t('actions.textCopied') }))
  }

  return (
    <li className="grid gap-1.5 py-3.5">
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-fg-subtle">
        <b className="text-sm font-semibold text-fg">{name}</b>
        {item.thread_root_id ? (
          <span className="inline-flex items-center gap-1">
            <CornerDownRight aria-hidden className="size-3" />
            {t('scheduled.inThread')}
          </span>
        ) : null}
        <span className="inline-flex items-center gap-1">
          <CalendarClock aria-hidden className="size-3" />
          {sent
            ? t('scheduled.sentAt', { when: formatMoment(at, zone, i18n.language) })
            : formatMoment(at, zone, i18n.language)}
        </span>
      </div>

      {failed ? (
        <p role="alert" className="flex items-start gap-1.5 text-sm text-warning-text">
          <TriangleAlert aria-hidden className="mt-0.5 size-3.5 shrink-0" />
          <span>
            {t(
              item.failure === 'conversation.managers_post'
                ? 'scheduled.reasons.managers_post'
                : item.failure === 'message.not_delivered'
                  ? 'scheduled.reasons.not_delivered'
                  : `scheduled.reasons.${final ? (item.failure as 'no_access' | 'archived') : 'other'}`,
              {
                code: item.failure ?? '',
              },
            )}
          </span>
        </p>
      ) : null}

      {sent ? (
        item.message_id ? (
          <Link
            to={paths.conversation(workspace.slug, item.conversation_id, item.message_id)}
            className="w-fit text-sm font-semibold text-secondary-text hover:underline"
          >
            {t('scheduled.openMessage')}
          </Link>
        ) : null
      ) : editing && conversation ? (
        <Composer
          conversation={conversation}
          people={people}
          channels={channels ?? []}
          placeholder={t('composer.editPlaceholder')}
          editing={{ markdown: item.body, onCancel: () => setEditing(false) }}
          autoFocus
          onSend={({ body }) => {
            setEditing(false)
            if (body !== item.body) update.mutate({ id: item.id, body })
          }}
        />
      ) : item.body ? (
        <MessageBody
          body={item.body}
          me={people.me}
          className="line-clamp-4 max-w-[68ch] text-sm"
        />
      ) : (
        <p className="text-sm text-fg-subtle italic">{t('scheduled.onlyFiles')}</p>
      )}

      {problem ? (
        <p role="alert" className="text-xs text-danger-text">
          {errorMessage(problem)}
        </p>
      ) : null}

      {sent || editing ? null : (
        <div className="-ml-2 flex flex-wrap items-center gap-1 pt-0.5">
          {!final ? (
            <Button
              size="sm"
              variant="ghost"
              loading={sendNow.isPending}
              onClick={() => sendNow.mutate(item.id)}
            >
              <Send aria-hidden />
              {failed ? t('scheduled.sendAgain') : t('scheduled.sendNow')}
            </Button>
          ) : (
            <Button size="sm" variant="ghost" onClick={copyText}>
              {t('actions.copyText')}
            </Button>
          )}
          {conversation && !final ? (
            <Button size="sm" variant="ghost" onClick={() => setEditing(true)}>
              {t('scheduled.edit')}
            </Button>
          ) : null}
          {!final ? (
            <Button size="sm" variant="ghost" onClick={() => setRescheduling(true)}>
              {t('scheduled.reschedule')}
            </Button>
          ) : null}
          <Button
            size="sm"
            variant="ghost"
            loading={cancel.isPending}
            onClick={remove}
            className="text-danger-text"
          >
            <Trash2 aria-hidden />
            {t('scheduled.delete')}
          </Button>
        </div>
      )}

      {rescheduling ? (
        <ScheduleDialog
          zone={zone}
          initial={at}
          busy={update.isPending}
          title={t('scheduled.rescheduleTitle')}
          confirmLabel={t('scheduled.rescheduleConfirm')}
          onConfirm={(next) =>
            update.mutate(
              { id: item.id, send_at: next.toISOString() },
              { onSuccess: () => setRescheduling(false) },
            )
          }
          onClose={() => setRescheduling(false)}
        />
      ) : null}
    </li>
  )
}
