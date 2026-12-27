import { Bell, BellOff, X } from 'lucide-react'
import { useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { WaitingMessages } from '@/features/app/WaitingMessages'
import { api, isApiError } from '@/api/client'
import { useWorkspaces } from '@/api/hooks'
import { WorkspaceScope } from '@/features/shell/WorkspaceScope'
import { useConversation } from '../api'
import { useMessageActions } from '../actions'
import { LoadError } from '@/components/LoadError'
import { Button, IconButton } from '@/components/ui/Button'
import { Skeleton } from '@/components/ui/Skeleton'
import { EmptyState } from '@/components/ui/EmptyState'
import { useCurrentWorkspace } from '@/features/shell/WorkspaceContext'
import type { Conversation } from '../api'
import { AnsweringRow } from '../assistant/AnsweringRow'
import { useThreadQuestions } from '../assistant/answering'
import { EphemeralLines } from '../commands/EphemeralLines'
import { Composer } from '../composer/Composer'
import type { ComposerHandle } from '../composer/Composer'
import { StartCallButton } from '@/features/calls/StartCall'
import { MessageRow } from '../message/MessageRow'
import { sameAuthor } from '../message/author'
import type { RowContext } from '../message/MessageRow'
import { conversationTitle } from '../names'
import { MessageReferencesProvider, targetsOf } from '../references'
import { TypingLine } from './TypingLine'
import { useThread } from './useTimeline'

type GlobalReply = { anchor: string; sourceKey: string; writable: boolean }

/** A thread next to its conversation: the first message, the replies, a composer. */
export function ThreadPanel({
  conversation,
  rootId,
  context,
  onClose,
  target,
  onTargetShown,
  global,
}: {
  conversation: Conversation
  rootId: string
  context: RowContext
  onClose: () => void
  target?: string | null
  onTargetShown: (id: string) => void
  global: GlobalReply
}) {
  const source = useThread(rootId).query.data?.root.conversation_id
  const workspaces = useWorkspaces()
  const allowed = source && global.sourceKey.split(',').includes(source)
  const underlying = useConversation(allowed && source !== conversation.id ? source : undefined)
  const home = workspaces.find((workspace) => workspace.id === underlying.data?.workspace_id)
  if (source && !allowed) return null
  if (allowed && source !== conversation.id) {
    return home && underlying.data ? (
      <WorkspaceScope workspace={home}>
        <ReplyThread
          conversation={underlying.data}
          rootId={rootId}
          context={context}
          onClose={onClose}
          target={target}
          onTargetShown={onTargetShown}
          global={global}
        />
      </WorkspaceScope>
    ) : (
      <Skeleton className="m-4 h-24" />
    )
  }
  return (
    <ReplyThread
      conversation={conversation}
      rootId={rootId}
      context={context}
      onClose={onClose}
      target={target}
      onTargetShown={onTargetShown}
      global={global}
    />
  )
}

function ReplyThread({
  conversation,
  rootId,
  context: parentContext,
  onClose,
  target,
  onTargetShown,
  global,
}: {
  conversation: Conversation
  rootId: string
  context: RowContext
  onClose: () => void
  target?: string | null
  onTargetShown: (id: string) => void
  global: GlobalReply
}) {
  const { t } = useTranslation('conversations')
  const people = parentContext.people
  const actions = useMessageActions(conversation, people.me, global.anchor, global.sourceKey)
  const composer = useRef<ComposerHandle | null>(null)
  const context = {
    ...parentContext,
    conversation,
    actions,
    // What is taken back here is written again here, not in the main timeline.
    putBack: (markdown: string) => composer.current?.putBack(markdown),
  }
  const { query, loadOlder, loadNewer, loadAround } = useThread(rootId)
  const [editingId, setEditingId] = useState<string | null>(null)
  const [lookup, setLookup] = useState<
    { id: string; kind: 'missing' } | { id: string; kind: 'error'; error: unknown } | null
  >(null)
  const scrollRef = useRef<HTMLDivElement>(null)
  const title =
    conversation.kind === 'channel'
      ? `#${conversation.name}`
      : conversationTitle(conversation, people, t)
  const thread = query.data
  const count = thread?.items.length ?? 0
  const loaded = Boolean(thread)
  const targetMessage =
    target === rootId ? thread?.root : thread?.items.find((reply) => reply.id === target)
  const targetLoaded = Boolean(
    targetMessage && !targetMessage.withheld && !targetMessage.deleted_at,
  )
  const targetLookup = lookup?.id === target ? lookup : null
  const locatingTarget = Boolean(target && !targetLoaded && !targetLookup)
  const workspace = useCurrentWorkspace()
  // The replies cite pages and memories too (an answer of Syna, its sources): resolved here.
  const targets = useMemo(() => (thread ? targetsOf([thread.root, ...thread.items]) : []), [thread])
  const questions = useThreadQuestions(rootId)

  // Opening a thread reads the notifications about it.
  useEffect(() => {
    void api.POST('/api/v1/messaging/notifications/read', { body: { thread_root_id: rootId } })
  }, [rootId, count])

  useEffect(() => {
    if (!target || !locatingTarget || !loaded || query.isFetching) return
    const controller = new AbortController()
    const missing = () => setLookup({ id: target, kind: 'missing' })
    void loadAround(target, controller.signal).then(
      (found) => {
        if (!found && !controller.signal.aborted) missing()
      },
      (error: unknown) => {
        if (controller.signal.aborted) return
        if (isApiError(error, 404) || isApiError(error, 403)) missing()
        else setLookup({ id: target, kind: 'error', error })
      },
    )
    return () => controller.abort()
  }, [loadAround, loaded, locatingTarget, query.isFetching, target])

  // New replies scroll into view; the first time, the end of the thread shows.
  useLayoutEffect(() => {
    const element = scrollRef.current
    if (!element) return
    if (target) {
      const row = targetLoaded && element.querySelector(`[data-message-id="${target}"]`)
      if (row) {
        row.scrollIntoView({ block: 'center' })
        onTargetShown(target)
      }
      return
    }
    element.scrollTop = element.scrollHeight
  }, [count, onTargetShown, query.isError, target, targetLoaded, questions.length])

  return (
    <MessageReferencesProvider workspace={workspace} targets={targets}>
      <header className="flex h-(--topbar-height) shrink-0 items-center gap-2 border-b border-glass-divider pr-2 pl-4">
        <h2 className="font-display text-lg font-semibold tracking-heading">{t('thread.title')}</h2>
        <span className="min-w-0 truncate text-sm text-fg-subtle">{title}</span>
        <span className="ml-auto flex items-center gap-0.5">
          {global.writable && <StartCallButton conversation={conversation} threadRootId={rootId} />}
          {thread ? (
            <IconButton
              label={thread.following ? t('thread.unfollow') : t('thread.follow')}
              icon={thread.following ? <Bell aria-hidden /> : <BellOff aria-hidden />}
              aria-pressed={thread.following}
              onClick={() => actions.follow(rootId, !thread.following)}
            />
          ) : null}
          <IconButton
            label={t('thread.close')}
            icon={<X aria-hidden />}
            tooltip={false}
            onClick={onClose}
          />
        </span>
      </header>
      <div ref={scrollRef} className="min-h-0 flex-1 overflow-y-auto overscroll-contain px-4 py-3">
        {query.isPending || (locatingTarget && !query.isError) ? (
          <div aria-busy className="grid gap-4">
            <span className="sr-only">{t('thread.loading')}</span>
            <Skeleton className="h-24 rounded-lg" />
            <Skeleton className="w-3/4" />
            <Skeleton className="w-1/2" />
          </div>
        ) : query.isError ? (
          <LoadError error={query.error} onRetry={() => void query.refetch()} />
        ) : !thread ? null : (
          <>
            {!targetLoaded && targetLookup?.kind === 'error' ? (
              <LoadError error={targetLookup.error} onRetry={() => setLookup(null)} />
            ) : !targetLoaded && targetLookup?.kind === 'missing' ? (
              <p role="status" className="pb-3 text-sm text-fg-muted">
                {t('list.targetMissing')}
              </p>
            ) : null}
            <div className="paper rounded-lg px-4 py-3">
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
            {thread.items.length || !questions.length ? (
              <div className="mt-3 mb-1 flex items-center gap-3 text-xs font-semibold text-fg-subtle after:h-px after:flex-1 after:bg-glass-divider">
                {thread.items.length
                  ? t('thread.replies', {
                      count: Math.max(thread.root.reply_count, thread.items.length),
                    })
                  : t('thread.noReplies')}
              </div>
            ) : null}
            {thread.items.length === 0 && !questions.length ? (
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
                    sameAuthor(previous, reply) &&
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
                      highlighted={targetLoaded && target === reply.id}
                      compact
                      tabStop={index === thread.items.length - 1}
                    />
                  )
                })}
              </div>
            )}
            {thread.hasNewer ? (
              <Button size="sm" variant="ghost" className="mt-3" onClick={() => void loadNewer()}>
                {t('thread.newer')}
              </Button>
            ) : null}
            {questions.map((question) => (
              <AnsweringRow
                key={question.messageId}
                question={question}
                onAskAgain={(body) =>
                  actions.send({ body, attachments: [], broadcast: false, previews: {} }, rootId)
                }
                className="mt-3"
              />
            ))}
          </>
        )}
      </div>
      <TypingLine
        conversationId={conversation.id}
        threadId={rootId}
        people={people}
        className="px-4"
      />
      {thread && !locatingTarget && global.writable && !conversation.archived_at ? (
        <div className="shrink-0 px-3 pb-3">
          <EphemeralLines
            conversationId={conversation.id}
            threadRootId={rootId}
            me={people.me}
            className="mb-2"
          />
          <WaitingMessages
            conversations={[conversation.id]}
            threadRootId={rootId}
            className="mb-2"
          />
          <Composer
            conversation={conversation}
            rootId={rootId}
            people={people}
            channels={context.channels}
            placeholder={t('composer.replyPlaceholder')}
            readable={context.readable}
            surface="inset"
            autoFocus
            handleRef={(handle) => {
              composer.current = handle
            }}
            onSend={(message) => actions.send(message, rootId)}
          />
        </div>
      ) : null}
    </MessageReferencesProvider>
  )
}
