import { ArrowUpRight, MessagesSquare, X } from 'lucide-react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Suspense, useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useNavigate } from 'react-router'
import { WaitingMessages } from '@/features/app/WaitingMessages'
import { api, unwrap } from '@/api/client'
import { errorMessage } from '@/api/errors'
import { useProjects } from '@/api/hooks'
import type { Workspace } from '@/api/hooks'
import { useRealtime } from '@/api/RealtimeProvider'
import { FormAlert } from '@/components/FormAlert'
import { lazyWithRecovery } from '@/components/LazyLoad'
import { LoadError } from '@/components/LoadError'
import { Count } from '@/components/ui/Badge'
import { Button, IconButton } from '@/components/ui/Button'
import { EmptyState } from '@/components/ui/EmptyState'
import { Skeleton } from '@/components/ui/Skeleton'
import { onScreen } from '@/lib/frame'
import { paths } from '@/lib/paths'
import { useToast } from '@/lib/toast'
import { useMessageActions } from '../actions'
import { conversationKeys, useConversations, useMembers, useSavedMessages } from '../api'
import type { Conversation, Message } from '../api'
import { useReadable } from '../audience'
import { readGlobalMessages } from '../global/api'
import { MessageRow } from '../message/MessageRow'
import type { RowContext } from '../message/MessageRow'
import { sameAuthor } from '../message/author'
import { usePeopleDirectory } from '../people'
import { MessageReferencesProvider, targetsOf } from '../references'
import { TypingLine } from './TypingLine'
import { useTimeline } from './useTimeline'

const Composer = lazyWithRecovery(() =>
  import('../composer/Composer').then(({ Composer }) => ({ default: Composer })),
)

const rowKey = (rowId: string) => [...conversationKeys.all, 'row', rowId] as const
const GROUP_MS = 5 * 60_000

/** The conversation of a database row, or null while nobody has started it. */
function useRowConversation(rowId: string) {
  return useQuery({
    queryKey: rowKey(rowId),
    queryFn: () =>
      unwrap(
        api.GET('/api/v1/rows/{row_id}/conversation', { params: { path: { row_id: rowId } } }),
      ),
    staleTime: 60_000,
    retry: false,
  })
}

/** Opens the chat of a row, saying how much of it is unread. */
export function RowChatButton({
  rowId,
  open,
  onToggle,
}: {
  rowId: string
  open: boolean
  onToggle: () => void
}) {
  const { t } = useTranslation('conversations')
  const conversation = useRowConversation(rowId).data
  const mine = useConversations(conversation?.workspace_id).data?.find(
    (item) => item.id === conversation?.id,
  )
  const unread = open ? 0 : (mine?.membership?.unread_count ?? 0)
  return (
    <Button variant={open ? 'secondary' : 'ghost'} size="sm" aria-pressed={open} onClick={onToggle}>
      <MessagesSquare aria-hidden />
      {t('rowChat.title')}
      {unread ? <Count value={unread} /> : null}
    </Button>
  )
}

/** The chat of a row beside its page: the same conversation as in Messages. */
export function RowChat({
  rowId,
  workspace,
  onClose,
}: {
  rowId: string
  workspace: Workspace
  onClose: () => void
}) {
  const { t } = useTranslation('conversations')
  const queryClient = useQueryClient()
  const found = useRowConversation(rowId)
  const start = useMutation({
    mutationFn: () =>
      unwrap(
        api.POST('/api/v1/rows/{row_id}/conversation', { params: { path: { row_id: rowId } } }),
      ),
    onSuccess: (conversation) => queryClient.setQueryData(rowKey(rowId), conversation),
  })
  const conversation = found.data
  return (
    <>
      <header className="flex h-(--topbar-height) shrink-0 items-center gap-1 border-b border-glass-divider pr-2 pl-4">
        <h2 className="mr-auto font-display text-lg font-semibold tracking-heading">
          {t('rowChat.title')}
        </h2>
        {conversation ? (
          <Button asChild size="sm" variant="ghost">
            <Link to={paths.messageThread(conversation.id)}>
              {t('rowChat.open')}
              <ArrowUpRight aria-hidden />
            </Link>
          </Button>
        ) : null}
        <IconButton
          label={t('rowChat.close')}
          icon={<X aria-hidden />}
          tooltip={false}
          onClick={onClose}
        />
      </header>
      {found.isPending ? (
        <Skeleton className="m-4 h-24" />
      ) : found.isError ? (
        <div className="p-4">
          <LoadError error={found.error} onRetry={() => void found.refetch()} />
        </div>
      ) : conversation ? (
        <Talk key={conversation.id} conversation={conversation} workspace={workspace} />
      ) : (
        <div className="grid gap-3 p-4">
          {start.isError ? <FormAlert>{errorMessage(start.error)}</FormAlert> : null}
          <EmptyState
            title={t('rowChat.emptyTitle')}
            description={t('rowChat.emptyBody')}
            actions={
              <Button variant="primary" loading={start.isPending} onClick={() => start.mutate()}>
                {t('rowChat.start')}
              </Button>
            }
          />
        </div>
      )}
    </>
  )
}

function Talk({ conversation, workspace }: { conversation: Conversation; workspace: Workspace }) {
  const { t } = useTranslation('conversations')
  const navigate = useNavigate()
  const notify = useToast()
  const { id } = conversation
  const people = usePeopleDirectory()
  const { query, loadOlder } = useTimeline(id, id)
  const members = useMembers(id)
  const saved = useSavedMessages(workspace.id)
  const list = useConversations(workspace.id)
  const project = useProjects(workspace.id).data?.find(
    (item) => item.id === conversation.project_id,
  )
  const readable = useReadable(conversation, project, members.data, people)
  const actions = useMessageActions(conversation, people.me, id, id)
  const [editingId, setEditingId] = useState<string | null>(null)
  const channels = useMemo(
    () => (list.data ?? []).filter((item) => item.kind === 'channel' && !item.archived_at),
    [list.data],
  )
  const savedIds = useMemo(() => new Set(saved.data?.map((item) => item.message.id)), [saved.data])
  const openThread = useCallback(
    (reply: string) => void navigate(paths.messageThread(id, { reply })),
    [id, navigate],
  )
  const context: RowContext = {
    conversation,
    people,
    actions,
    channels,
    readable,
    savedIds,
    openThread,
    linkTo: (message: Pick<Message, 'id' | 'conversation_id' | 'thread_root_id'>) =>
      paths.messageThread(id, {
        reply: message.thread_root_id ?? undefined,
        message: message.id,
      }),
    say: (text: string) => notify({ title: text }),
    readOnly: false,
  }
  const items = useMemo(
    () => (query.data?.items ?? []).filter((item) => !item.thread_root_id || item.broadcast),
    [query.data],
  )
  const targets = useMemo(() => targetsOf(items), [items])
  const last = items.at(-1)

  // What shows here is read, once the person is in the conversation.
  const joined = list.data?.some((item) => item.id === id)
  const lastSeq = last && !last.outgoing ? last.seq : undefined
  const readUpTo = useCallback(() => {
    if (joined && lastSeq !== undefined && onScreen())
      void readGlobalMessages(id, { [id]: lastSeq })
  }, [id, joined, lastSeq])
  useEffect(readUpTo, [readUpTo])
  useEffect(() => {
    document.addEventListener('visibilitychange', readUpTo)
    return () => document.removeEventListener('visibilitychange', readUpTo)
  }, [readUpTo])

  const scroller = useRef<HTMLDivElement>(null)
  const atEnd = useRef(true)
  useLayoutEffect(() => {
    const element = scroller.current
    if (element && atEnd.current) element.scrollTop = element.scrollHeight
  }, [last?.id])
  useRealtime('access.changed', () => void query.refetch())

  return (
    <MessageReferencesProvider workspace={workspace} targets={targets}>
      <div
        ref={scroller}
        role="log"
        aria-label={t('list.label', { name: conversation.name ?? '' })}
        tabIndex={0}
        onScroll={({ currentTarget: element }) => {
          atEnd.current = element.scrollHeight - element.scrollTop - element.clientHeight < 40
        }}
        className="min-h-0 flex-1 overflow-y-auto overscroll-contain px-4 py-3"
      >
        {query.isPending ? (
          <Skeleton className="h-24" />
        ) : query.isError ? (
          <LoadError error={query.error} onRetry={() => void query.refetch()} />
        ) : (
          <>
            {query.data.hasOlder ? (
              <Button
                size="sm"
                variant="ghost"
                onClick={() => {
                  atEnd.current = false
                  void loadOlder(() => undefined)
                }}
              >
                {t('rowChat.older')}
              </Button>
            ) : null}
            {items.length ? null : (
              <p className="py-6 text-center text-sm text-fg-subtle">{t('rowChat.quiet')}</p>
            )}
            {items.map((message, index) => {
              const previous = items[index - 1]
              return (
                <MessageRow
                  key={message.id}
                  message={message}
                  grouped={Boolean(
                    previous &&
                    !previous.system &&
                    sameAuthor(previous, message) &&
                    Date.parse(message.created_at) - Date.parse(previous.created_at) < GROUP_MS,
                  )}
                  context={context}
                  editing={editingId === message.id}
                  onEditingChange={(editing) => setEditingId(editing ? message.id : null)}
                  compact
                  tabStop={index === items.length - 1}
                />
              )
            })}
          </>
        )}
      </div>
      <TypingLine conversationId={id} threadId={null} people={people} className="px-4" />
      <div className="shrink-0 px-3 pb-3">
        <WaitingMessages conversations={[id]} className="mb-2" />
        <Suspense fallback={<div className="h-16" aria-busy />}>
          <Composer
            conversation={conversation}
            people={people}
            channels={channels}
            placeholder={t('rowChat.placeholder')}
            readable={readable}
            surface="inset"
            onSend={(message) => {
              atEnd.current = true
              actions.send(message)
            }}
          />
        </Suspense>
      </div>
    </MessageReferencesProvider>
  )
}
