import { ArrowLeft, Bell, BellOff, X } from 'lucide-react'
import { useEffect, useLayoutEffect, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { api } from '@/api/client'
import { LoadError } from '@/components/LoadError'
import { Button, IconButton } from '@/components/ui/Button'
import { Skeleton } from '@/components/ui/Skeleton'
import { EmptyState } from '@/components/ui/EmptyState'
import { cn } from '@/lib/cn'
import type { Conversation } from '../api'
import { Composer } from '../composer/Composer'
import type { ComposerHandle } from '../composer/Composer'
import { useTyping } from '../events'
import { MessageRow } from '../message/MessageRow'
import type { RowContext } from '../message/MessageRow'
import { conversationTitle } from '../names'
import { TypingLine } from './TypingLine'
import { useThread } from './useTimeline'

/** A thread next to its conversation: the first message, the replies, a composer. */
export function ThreadPanel({
  conversation,
  rootId,
  context,
  onClose,
  fullView,
  target,
}: {
  conversation: Conversation
  rootId: string
  context: RowContext
  onClose: () => void
  /** On narrow screens the thread takes the whole view, with a way back. */
  fullView: boolean
  target?: string | null
}) {
  const { t } = useTranslation('conversations')
  const { people, actions } = context
  const { query, loadOlder } = useThread(rootId)
  const [editingId, setEditingId] = useState<string | null>(null)
  const scrollRef = useRef<HTMLDivElement>(null)
  const composer = useRef<ComposerHandle | null>(null)
  const typing = useTyping(conversation.id, rootId, people.me)
  const title =
    conversation.kind === 'channel'
      ? `#${conversation.name}`
      : conversationTitle(conversation, people, t)
  const thread = query.data
  const count = thread?.items.length ?? 0

  // Opening a thread reads the notifications about it.
  useEffect(() => {
    void api.POST('/api/v1/messaging/notifications/read', { body: { thread_root_id: rootId } })
  }, [rootId, count])

  // New replies scroll into view; the first time, the end of the thread shows.
  useLayoutEffect(() => {
    const element = scrollRef.current
    if (!element) return
    if (target) {
      element.querySelector(`[data-message-id="${target}"]`)?.scrollIntoView({ block: 'center' })
      return
    }
    element.scrollTop = element.scrollHeight
  }, [count, target])

  return (
    <section
      aria-label={t('thread.label')}
      className={cn('flex h-full min-h-0 flex-col bg-panel', !fullView && 'border-l border-border')}
    >
      <header className="flex h-(--topbar-height) shrink-0 items-center gap-2 border-b border-border px-3">
        {fullView ? (
          <IconButton label={t('thread.back')} icon={<ArrowLeft aria-hidden />} onClick={onClose} />
        ) : null}
        <h2 className="font-display text-md font-semibold tracking-heading">{t('thread.title')}</h2>
        <span className="min-w-0 truncate text-sm text-fg-subtle">{title}</span>
        <span className="ml-auto flex items-center gap-0.5">
          {thread ? (
            <IconButton
              label={thread.following ? t('thread.unfollow') : t('thread.follow')}
              icon={thread.following ? <Bell aria-hidden /> : <BellOff aria-hidden />}
              aria-pressed={thread.following}
              onClick={() => actions.follow(rootId, !thread.following)}
            />
          ) : null}
          {fullView ? null : (
            <IconButton label={t('thread.close')} icon={<X aria-hidden />} onClick={onClose} />
          )}
        </span>
      </header>
      <div ref={scrollRef} className="min-h-0 flex-1 overflow-y-auto overscroll-contain px-4 py-3">
        {query.isPending ? (
          <div aria-busy className="grid gap-4">
            <span className="sr-only">{t('thread.loading')}</span>
            <Skeleton className="h-20 rounded-lg" />
            <Skeleton className="w-3/4" />
            <Skeleton className="w-1/2" />
          </div>
        ) : query.isError ? (
          <LoadError error={query.error} onRetry={() => void query.refetch()} />
        ) : !thread ? null : (
          <>
            <div className="rounded-lg border border-border bg-surface px-3 py-2.5 shadow-control">
              <MessageRow
                message={thread.root}
                grouped={false}
                context={context}
                editing={editingId === thread.root.id}
                onEditingChange={(editing) => setEditingId(editing ? thread.root.id : null)}
                compact
              />
            </div>
            {thread.hasOlder ? (
              <Button size="sm" variant="ghost" className="mt-3" onClick={() => void loadOlder()}>
                {t('thread.older')}
              </Button>
            ) : null}
            <div className="mt-3 mb-1 flex items-center gap-3 text-xs font-semibold text-fg-subtle after:h-px after:flex-1 after:bg-border">
              {thread.items.length
                ? t('thread.replies', {
                    count: Math.max(thread.root.reply_count, thread.items.length),
                  })
                : t('thread.noReplies')}
            </div>
            {thread.items.length === 0 ? (
              <EmptyState
                title={t('thread.emptyTitle')}
                description={t('thread.emptyBody')}
                className="py-6"
              />
            ) : (
              <div className="grid">
                {thread.items.map((reply, index) => {
                  const previous = thread.items[index - 1]
                  const grouped = Boolean(
                    previous &&
                    previous.author_id === reply.author_id &&
                    Date.parse(reply.created_at) - Date.parse(previous.created_at) < 5 * 60_000,
                  )
                  return (
                    <MessageRow
                      key={reply.id}
                      message={reply}
                      grouped={grouped}
                      context={context}
                      editing={editingId === reply.id}
                      onEditingChange={(editing) => setEditingId(editing ? reply.id : null)}
                      highlighted={target === reply.id}
                      compact
                      tabStop={index === thread.items.length - 1}
                    />
                  )
                })}
              </div>
            )}
          </>
        )}
      </div>
      <TypingLine userIds={typing} people={people} className="px-4" />
      {thread && !conversation.archived_at ? (
        <div className="shrink-0 px-3 pb-3">
          <Composer
            conversation={conversation}
            rootId={rootId}
            people={people}
            channels={context.channels}
            placeholder={t('composer.replyPlaceholder')}
            readable={context.readable}
            autoFocus
            handleRef={(handle) => {
              composer.current = handle
            }}
            onSend={(message) => actions.send(message, rootId)}
          />
        </div>
      ) : null}
    </section>
  )
}
