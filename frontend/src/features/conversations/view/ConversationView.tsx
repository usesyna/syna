import { Archive, BellOff, Hash, Lock, Users } from 'lucide-react'
import { lazy, Suspense, useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { useNavigate } from 'react-router'
import { errorMessage } from '@/api/errors'
import { useLevels, useProjects } from '@/api/hooks'
import { useRealtime } from '@/api/RealtimeProvider'
import { Avatar } from '@/components/ui/Avatar'
import { Button } from '@/components/ui/Button'
import { useCurrentWorkspace, usePageTitle } from '@/features/shell/WorkspaceContext'
import { useFileDrag } from '@/features/files/FileDrop'
import { DockedPanel } from '@/features/shell/DockedPanel'
import { ToolPage } from '@/features/shell/ToolPage'
import { cn } from '@/lib/cn'
import { paths } from '@/lib/paths'
import { PHONE, useMediaQuery } from '@/lib/useMediaQuery'
import { useToast } from '@/lib/toast'
import { useMessageActions } from '../actions'
import { useOpenAnswerThread } from '../assistant/answering'
import { useConversationAction, useConversations, useMembers, useSavedMessages } from '../api'
import type { Conversation, Message } from '../api'
import { audienceSentence, useReadable } from '../audience'
import { EphemeralLines } from '../commands/EphemeralLines'
import type { ComposerHandle } from '../composer/Composer'
import { lastOwn, inTimeline } from '../timeline'
import { MessageReferencesProvider, targetsOf } from '../references'
import type { RowContext } from '../message/MessageRow'
import { conversationTitle, othersOf } from '../names'
import { usePeopleDirectory } from '../people'
import { ConversationHeader } from './ConversationHeader'
import { COLUMN, MessageList, MessageListSkeleton } from './MessageList'
import { ConnectionNotice } from './ConnectionNotice'
import { SearchPanel } from './SearchPanel'
import { TypingLine } from './TypingLine'
import { useTimeline } from './useTimeline'
import { LoadError } from '@/components/LoadError'

const Composer = lazy(() =>
  import('../composer/Composer').then(({ Composer }) => ({ default: Composer })),
)
const ThreadPanel = lazy(() =>
  import('./ThreadPanel').then(({ ThreadPanel }) => ({ default: ThreadPanel })),
)

interface ConversationViewProps {
  conversation: Conversation
  threadId: string | null
  target: string | null
}

/** A conversation: its messages, the composer, and a thread or a search beside it. */
export function ConversationView({ conversation, threadId, target }: ConversationViewProps) {
  const { t } = useTranslation('conversations')
  const { t: tCommon } = useTranslation()
  const navigate = useNavigate()
  const notify = useToast()
  const workspace = useCurrentWorkspace()
  const people = usePeopleDirectory()
  const phone = useMediaQuery(PHONE)
  const timeline = useTimeline(conversation.id)
  const members = useMembers(conversation.id)
  const saved = useSavedMessages(workspace.id)
  const list = useConversations(workspace.id)
  const project = useProjects(workspace.id).data?.find(
    (item) => item.id === conversation.project_id,
  )
  const level = useLevels(workspace.id).data?.find((item) => item.rank === conversation.level_rank)
  const actions = useMessageActions(conversation, people.me)
  const join = useConversationAction(conversation.id, 'join')
  const unarchive = useConversationAction(conversation.id, 'unarchive')
  const composer = useRef<ComposerHandle | null>(null)
  const [composerHeight, setComposerHeight] = useState(120)
  const [searching, setSearching] = useState(false)
  const [announcement, setAnnouncement] = useState('')
  const [pendingTarget, setPendingTarget] = useState<string | null>(target)
  const [missingTarget, setMissingTarget] = useState(false)
  const title = conversationTitle(conversation, people, t)
  // A direct conversation with someone who paused notifications says so above the composer.
  const peers = othersOf(conversation, people.me)
  const pausedPeer =
    conversation.kind === 'direct' && peers.length === 1 && people.paused(peers[0]!)
      ? peers[0]!
      : null
  const ws = workspace.slug
  const archived = Boolean(conversation.archived_at)
  const member = Boolean(conversation.membership)

  usePageTitle(
    { label: t('nav.title'), href: paths.conversations(ws) },
    conversation.kind === 'channel' ? `#${title}` : title,
  )

  // Where the unread messages start, as it was when the conversation opened.
  const [unreadAfter, setUnreadAfter] = useState<number | null>(() => {
    const membership = conversation.membership
    return membership && membership.last_read_seq < conversation.last_seq
      ? membership.last_read_seq
      : null
  })
  const lastRead = conversation.membership?.last_read_seq
  const previousRead = useRef(lastRead)
  useEffect(() => {
    // Marked unread from a message: the marker moves there.
    if (
      lastRead !== undefined &&
      previousRead.current !== undefined &&
      lastRead < previousRead.current
    ) {
      setUnreadAfter(lastRead)
    }
    previousRead.current = lastRead
  }, [lastRead])

  // A new link to a message: look for it again.
  const [linked, setLinked] = useState(target)
  if (linked !== target) {
    setLinked(target)
    setPendingTarget(target)
    setMissingTarget(false)
  }
  useEffect(() => {
    if (!pendingTarget) return
    void timeline.loadAround(pendingTarget).then((found) => {
      if (!found) {
        setMissingTarget(true)
        setPendingTarget(null)
      }
    })
    // Only when the target changes.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [pendingTarget])

  const savedIds = useMemo(() => new Set(saved.data?.map((item) => item.message.id)), [saved.data])
  const channels = useMemo(
    () => (list.data ?? []).filter((item) => item.kind === 'channel' && !item.archived_at),
    [list.data],
  )
  const readable = useReadable(conversation, project, members.data, people)

  const openThread = useCallback(
    (rootId: string) => void navigate(paths.conversationThread(ws, conversation.id, rootId)),
    [navigate, ws, conversation.id],
  )
  // A question to Syna: its thread opens, where "Syna is answering…" and then the answer show.
  useOpenAnswerThread(conversation.id, openThread)
  const say = useCallback((text: string) => notify({ title: text }), [notify])
  const linkTo = useCallback(
    (message: Message) =>
      message.thread_root_id
        ? `${paths.conversationThread(ws, message.conversation_id, message.thread_root_id)}?message=${message.id}`
        : paths.conversation(ws, message.conversation_id, message.id),
    [ws],
  )

  const context = useMemo<RowContext>(
    () => ({
      conversation,
      people,
      actions,
      channels,
      readable,
      savedIds,
      openThread,
      linkTo,
      say,
    }),
    [conversation, people, actions, channels, readable, savedIds, openThread, linkTo, say],
  )

  const items = timeline.query.data?.items
  const targets = useMemo(() => targetsOf(items ?? []), [items])
  const joins = useMemo(
    () =>
      (members.data ?? [])
        .filter(
          (entry) =>
            conversation.kind === 'channel' &&
            Date.parse(entry.joined_at) - Date.parse(conversation.created_at) > 60_000,
        )
        .map((entry) => ({ userId: entry.user_id, at: entry.joined_at })),
    [members.data, conversation.kind, conversation.created_at],
  )

  const readToEnd = useCallback(() => {
    const membership = conversation.membership
    if (!membership || document.visibilityState !== 'visible') return
    if (
      membership.unread_count > 0 ||
      membership.mention_count > 0 ||
      membership.last_read_seq < conversation.last_seq
    ) {
      actions.readUpTo()
    }
  }, [conversation.membership, conversation.last_seq, actions])

  // New messages from others are said once, without flooding a screen reader.
  const heard = useRef<{
    count: number
    names: Set<string>
    timer?: ReturnType<typeof setTimeout>
  }>({
    count: 0,
    names: new Set(),
  })
  useRealtime<{ message: Message }>('message.created', ({ message }) => {
    if (message.conversation_id !== conversation.id || message.author_id === people.me) return
    // A system line notifies nobody: it reads in the list, not aloud.
    if (!inTimeline(message) || message.system) return
    const state = heard.current
    state.count += 1
    state.names.add(people.name(message.author_id) ?? t('people.someone'))
    if (state.timer) return
    state.timer = setTimeout(() => {
      setAnnouncement(
        state.count === 1
          ? t('live.one', { name: [...state.names][0] })
          : t('live.many', { count: state.count, names: [...state.names].join(', ') }),
      )
      heard.current = { count: 0, names: new Set() }
    }, 1500)
  })

  // Files dropped anywhere on the conversation go to the composer.
  const dragging = useFileDrag({
    enabled: member && !archived,
    onDrop: ({ files }) => composer.current?.addFiles(files),
  })

  const composerBox = useRef<HTMLDivElement>(null)
  useEffect(() => {
    const element = composerBox.current
    if (!element) return
    const observer = new ResizeObserver(() => setComposerHeight(element.offsetHeight + 16))
    observer.observe(element)
    return () => observer.disconnect()
  }, [member, archived])

  const startEditing = useRef<((messageId: string) => void) | null>(null)
  const editLast = useCallback(() => {
    const mine = lastOwn(timeline.query.data, people.me)
    if (mine) startEditing.current?.(mine.id)
  }, [timeline.query.data, people.me])

  const showThread = Boolean(threadId)
  const closeThread = () => void navigate(paths.conversation(ws, conversation.id))
  const audience = audienceSentence(
    conversation,
    { project, level, memberCount: members.data?.length, people },
    t,
    tCommon,
  )

  const intro = (
    <Intro conversation={conversation} title={title} audience={audience} people={people} />
  )

  return (
    <MessageReferencesProvider workspace={workspace} targets={targets}>
      <ConversationHeader
        conversation={conversation}
        title={title}
        audience={audience}
        project={project}
        level={level}
        members={members.data}
        people={people}
        onSearch={() => {
          setSearching(true)
          if (showThread) closeThread()
        }}
        onJump={(message) => void navigate(linkTo(message))}
      />
      <ToolPage>
        <section aria-label={title} className="relative flex min-h-0 min-w-0 flex-1 flex-col">
          <ConnectionNotice />
          {missingTarget ? (
            <p
              role="status"
              className="border-b border-glass-divider bg-glass-hover px-4 py-2 text-sm text-fg-muted sm:px-8"
            >
              {t('list.targetMissing')}
            </p>
          ) : null}
          {timeline.query.isPending ? (
            <MessageListSkeleton />
          ) : timeline.query.isError ? (
            <div className="grid flex-1 place-items-center p-6">
              <LoadError
                error={timeline.query.error}
                onRetry={() => void timeline.query.refetch()}
              />
            </div>
          ) : (
            <MessageList
              key={conversation.id}
              conversationId={conversation.id}
              timeline={timeline.query.data}
              context={context}
              unreadAfter={unreadAfter}
              joins={joins}
              loadOlder={timeline.loadOlder}
              loadNewer={timeline.loadNewer}
              loadLatest={timeline.loadLatest}
              target={pendingTarget}
              onTargetShown={() => setPendingTarget(null)}
              start={intro}
              footer={
                <TypingLine
                  conversationId={conversation.id}
                  threadId={null}
                  people={people}
                  className="px-4 pl-[4.25rem] sm:px-8 sm:pl-[5.25rem]"
                />
              }
              bottomInset={composerHeight}
              onReadToEnd={readToEnd}
              onEscape={() => composer.current?.focus()}
              editRef={startEditing}
              label={t('list.label', { name: title })}
            />
          )}
          <div
            ref={composerBox}
            className="absolute inset-x-2 bottom-2 z-(--z-bar) sm:inset-x-6 sm:bottom-4"
          >
            <div className={cn(COLUMN, 'sm:max-w-[52rem]')}>
              <EphemeralLines conversationId={conversation.id} me={people.me} className="mb-2" />
              {archived ? (
                <div className="flex flex-wrap items-center gap-3 glass rounded-xl px-4 py-3 text-sm text-fg-muted">
                  <Archive aria-hidden className="size-4 text-fg-subtle" />
                  <span className="flex-1">{t('view.archived')}</span>
                  {conversation.can_manage ? (
                    <Button
                      size="sm"
                      loading={unarchive.isPending}
                      onClick={() =>
                        unarchive.mutate(undefined, {
                          onError: (error) =>
                            notify({
                              tone: 'error',
                              title: t('view.unarchiveFailed'),
                              description: errorMessage(error),
                            }),
                        })
                      }
                    >
                      {t('view.unarchive')}
                    </Button>
                  ) : null}
                </div>
              ) : !member && conversation.kind === 'channel' ? (
                <div className="flex flex-wrap items-center gap-3 glass rounded-xl px-4 py-3 text-sm">
                  <span className="min-w-0 flex-1 text-fg-muted">
                    {t('view.previewing', { name: title })}
                  </span>
                  <Button
                    variant="primary"
                    size="sm"
                    loading={join.isPending}
                    onClick={() =>
                      join.mutate(undefined, {
                        onSuccess: () => notify({ title: t('view.joined', { name: title }) }),
                        onError: (error) =>
                          notify({
                            tone: 'error',
                            title: t('view.joinFailed'),
                            description: errorMessage(error),
                          }),
                      })
                    }
                  >
                    {t('view.join')}
                  </Button>
                </div>
              ) : (
                <>
                  {pausedPeer ? (
                    <p className="mb-1.5 flex items-center gap-1.5 px-3 text-xs text-fg-subtle">
                      <BellOff aria-hidden className="size-3.5 shrink-0" />
                      <span className="min-w-0 truncate">
                        {t('composer.pausedHint', { name: people.name(pausedPeer) ?? title })}
                      </span>
                    </p>
                  ) : null}
                  <Suspense fallback={<div className="h-16" aria-busy />}>
                    <Composer
                      conversation={conversation}
                      people={people}
                      channels={channels}
                      placeholder={
                        conversation.kind === 'channel'
                          ? t('composer.placeholderChannel', { name: title })
                          : t('composer.placeholderDirect', { name: title })
                      }
                      readable={readable}
                      // A phone keeps its keyboard down until the person asks for it.
                      autoFocus={!threadId && !phone}
                      onEditLast={editLast}
                      handleRef={(handle) => {
                        composer.current = handle
                      }}
                      onSend={(message) => actions.send(message)}
                      surface="bar"
                      className={cn(dragging && 'border-secondary ring-2 ring-focus-soft')}
                    />
                  </Suspense>
                </>
              )}
            </div>
          </div>
        </section>
        <DockedPanel
          label={t('thread.label')}
          open={showThread}
          onOpenChange={(open) => {
            if (!open) closeThread()
          }}
          className="overflow-y-hidden"
        >
          {showThread ? (
            <Suspense fallback={<MessageListSkeleton />}>
              <ThreadPanel
                key={threadId}
                conversation={conversation}
                rootId={threadId!}
                context={context}
                onClose={closeThread}
                target={target}
              />
            </Suspense>
          ) : null}
        </DockedPanel>
        <DockedPanel
          label={t('search.label')}
          open={searching && !showThread}
          onOpenChange={(open) => {
            if (!open) setSearching(false)
          }}
          className="overflow-y-hidden"
        >
          <SearchPanel
            conversation={conversation}
            title={title}
            people={people}
            onClose={() => setSearching(false)}
            onOpen={(message) => void navigate(linkTo(message))}
          />
        </DockedPanel>
      </ToolPage>
      <div role="status" aria-live="polite" className="sr-only">
        {announcement}
      </div>
    </MessageReferencesProvider>
  )
}

function Intro({
  conversation,
  title,
  audience,
  people,
}: {
  conversation: Conversation
  title: string
  audience: string
  people: ReturnType<typeof usePeopleDirectory>
}) {
  const { t, i18n } = useTranslation('conversations')
  const created = new Intl.DateTimeFormat(i18n.language, { dateStyle: 'long' }).format(
    new Date(conversation.created_at),
  )
  const creator = people.name(conversation.created_by_id)
  const others = othersOf(conversation, people.me)
  const memory = conversation.exclude_from_memory
    ? t('intro.memoryOff')
    : conversation.kind === 'channel'
      ? t('intro.memoryChannel')
      : t('intro.memoryDirect')
  return (
    <div className="max-w-[68ch]">
      {conversation.kind === 'channel' ? (
        <span className="grid size-12 place-items-center rounded-lg bg-secondary-soft text-secondary-text">
          {conversation.is_private ? (
            <Lock aria-hidden className="size-6" />
          ) : (
            <Hash aria-hidden className="size-6" />
          )}
        </span>
      ) : others.length ? (
        <span className="flex">
          {others.slice(0, 3).map((id, index) => (
            <Avatar
              key={id}
              name={people.name(id) ?? '?'}
              userId={id}
              size="lg"
              className={cn('size-12 text-base', index > 0 && '-ml-2 ring-2 ring-surface')}
              decorative
            />
          ))}
        </span>
      ) : (
        <span className="grid size-12 place-items-center rounded-lg bg-muted text-fg-muted">
          <Users aria-hidden className="size-6" />
        </span>
      )}
      <h2 className="mt-3 font-display text-2xl font-semibold tracking-heading">
        {conversation.kind === 'channel' ? `#${title}` : title}
      </h2>
      <p className="mt-1 text-md text-fg-muted">
        {conversation.kind === 'channel'
          ? creator
            ? t('intro.channelBy', { name: creator, date: created })
            : t('intro.channel', { date: created })
          : others.length
            ? t('intro.direct', { names: title })
            : t('intro.notes')}{' '}
        {conversation.description || null}
      </p>
      <p className="mt-3 text-sm text-fg-subtle">
        {audience}. {memory}
      </p>
    </div>
  )
}
