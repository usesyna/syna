import { Archive, Ban, BellOff, Hash, Lock, Megaphone, Users } from 'lucide-react'
import { useQueryClient } from '@tanstack/react-query'
import { Suspense, useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { lazyWithRecovery } from '@/components/LazyLoad'
import { useTranslation } from 'react-i18next'
import { useLocation, useNavigate } from 'react-router'
import { errorMessage } from '@/api/errors'
import type { Schemas } from '@/api/client'
import { useLevels, useProjects, useWorkspaces } from '@/api/hooks'
import { useRealtime } from '@/api/RealtimeProvider'
import { Avatar } from '@/components/ui/Avatar'
import { Button } from '@/components/ui/Button'
import { useRetentionText } from '@/features/retention/ConversationRetention'
import { useCurrentWorkspace } from '@/features/shell/WorkspaceContext'
import { useFileDrag } from '@/features/files/FileDrop'
import { useSetRead } from '@/features/notifications/api'
import { WaitingMessages } from '@/features/app/WaitingMessages'
import { DockedPanel } from '@/features/shell/DockedPanel'
import { ToolPage } from '@/features/shell/ToolPage'
import { onScreen } from '@/lib/frame'
import { cn } from '@/lib/cn'
import { paths } from '@/lib/paths'
import { usePhone } from '@/lib/layout'
import { useToast } from '@/lib/toast'
import { localPreviews, useMessageActions } from '../actions'
import { expectAnswer, useOpenAnswerThread } from '../assistant/answering'
import { useConversationAction, useConversations, useMembers, useSavedMessages } from '../api'
import type { Conversation, Message } from '../api'
import { audienceSentence, useReadable } from '../audience'
import { EphemeralLines } from '../commands/EphemeralLines'
import type { ComposerHandle } from '../composer/Composer'
import { legacyMergedDraftKey, mergedDraftKey } from '../composer/drafts'
import { lastOwn, inTimeline } from '../timeline'
import { applyMessage } from '../events'
import { MessageReferencesProvider, targetsOf } from '../references'
import type { RowContext } from '../message/MessageRow'
import { conversationTitle, othersOf } from '../names'
import { useIsBlocked } from '@/features/blocks/api'
import { useUnblock } from '@/features/blocks/Blocking'
import { usePeopleDirectory } from '../people'
import { PeerClock } from './PeerClock'
import { ConversationBar } from './ConversationBar'
import type { ConversationTab } from './ConversationBar'
import { ConversationHeader } from './ConversationHeader'
import { ConversationFiles } from '../manage/ConversationFiles'
import { PinnedMessages } from './PinnedMessages'
import { MessageList, MessageListSkeleton } from './MessageList'
import { WelcomeCard } from './WelcomeCard'
import { ConnectionNotice } from './ConnectionNotice'
import { SearchPanel } from './SearchPanel'
import { TypingLine } from './TypingLine'
import { useTimeline } from './useTimeline'
import { LoadError } from '@/components/LoadError'

const Composer = lazyWithRecovery(() =>
  import('../composer/Composer').then(({ Composer }) => ({ default: Composer })),
)
const ThreadPanel = lazyWithRecovery(() =>
  import('./ThreadPanel').then(({ ThreadPanel }) => ({ default: ThreadPanel })),
)
import {
  findMessageAt,
  globalKeys,
  postGlobalMessage,
  readGlobalMessages,
  resolveGlobalDestination,
  withGlobalAttachments,
} from '../global/api'
import type { GlobalThread } from '../global/api'
import { MergeExplanation } from '../global/ThreadHeading'
import { PersonProfile, PersonProfileTrigger } from '../global/PersonProfile'
import type { ProfilePerson } from '../global/PersonProfile'

interface ConversationViewProps {
  conversation: Conversation
  threadId: string | null
  target: string | null
  global: { anchor: string; thread: GlobalThread; split: boolean }
}

/** A conversation: its messages, the composer, and a thread or a search beside it. */
export function ConversationView({
  conversation,
  threadId,
  target,
  global,
}: ConversationViewProps) {
  const { t } = useTranslation('conversations')
  const { t: tCommon } = useTranslation()
  const { t: tBlocks } = useTranslation('blocks')
  const isBlocked = useIsBlocked()
  const unblocking = useUnblock()
  const navigate = useNavigate()
  const { key: navigationKey, state: navigationState } = useLocation()
  const reminderId = (navigationState as { reminderId?: string } | null)?.reminderId
  const { mutate: setRead } = useSetRead()
  const acknowledged = useRef<string | null>(null)
  const onTargetShown = useCallback(
    (id: string) => {
      if (!reminderId || id !== target || acknowledged.current === navigationKey) return
      acknowledged.current = navigationKey
      setRead({ id: reminderId, read: true })
    },
    [navigationKey, reminderId, setRead, target],
  )
  const notify = useToast()
  const queryClient = useQueryClient()
  const workspace = useCurrentWorkspace()
  const workspaces = useWorkspaces()
  const directory = usePeopleDirectory()
  const { anchor, thread, split } = global
  const resolveAttachmentDestination = useCallback(() => resolveGlobalDestination(anchor), [anchor])
  const sourceKey = thread.sources.map((source) => source.conversation_id).join(',')
  const people = useMemo(
    () => ({
      ...directory,
      name: (id: string | null | undefined) =>
        directory.name(id) ?? thread.participants.find((person) => person.user_id === id)?.name,
    }),
    [directory, thread.participants],
  )
  // As it opened: a change of size does not move the caret, take the focus or bring up a keyboard.
  // A phone keeps its keyboard down until the person asks for it.
  const phone = usePhone()
  const [startsWriting] = useState(!split && !phone)
  const timeline = useTimeline(anchor, sourceKey)
  const members = useMembers(conversation.id)
  const saved = useSavedMessages(workspace.id)
  const list = useConversations(workspace.id)
  const project = useProjects(workspace.id).data?.find(
    (item) => item.id === conversation.project_id,
  )
  const level = useLevels(workspace.id).data?.find((item) => item.rank === conversation.level_rank)
  const join = useConversationAction(conversation.id, 'join')
  const unarchive = useConversationAction(conversation.id, 'unarchive')
  const composer = useRef<ComposerHandle | null>(null)
  const queuedFiles = useRef<File[]>([])
  const attachComposer = useCallback((handle: ComposerHandle | null) => {
    composer.current = handle
    if (!handle || !queuedFiles.current.length) return
    // Wait for mount effects to settle before starting uploads.
    queueMicrotask(() => {
      if (composer.current !== handle) return
      const files = queuedFiles.current
      queuedFiles.current = []
      handle.addFiles(files)
    })
  }, [])
  const [composerHeight, setComposerHeight] = useState(120)
  const [searching, setSearching] = useState(false)
  const [tab, setTab] = useState<ConversationTab>('messages')
  const [profile, setProfile] = useState<ProfilePerson | null>(null)
  const showProfile = useCallback(
    (person: ProfilePerson) => {
      setSearching(false)
      setProfile(person)
    },
    [setSearching, setProfile],
  )
  const [announcement, setAnnouncement] = useState('')
  const timelineTarget = threadId ? null : target
  const [pendingTarget, setPendingTarget] = useState(timelineTarget)
  const [missingTarget, setMissingTarget] = useState(false)
  const title = conversationTitle(conversation, people, t)
  // A direct conversation with someone who paused notifications says so above the composer.
  const peers = othersOf(conversation, people.me)
  const blockedPeer =
    conversation.kind === 'direct' && peers.length === 1 && isBlocked(peers[0])
      ? { id: peers[0]!, name: people.name(peers[0]) ?? title }
      : null
  const pausedPeer =
    conversation.kind === 'direct' && peers.length === 1 && people.paused(peers[0]!)
      ? peers[0]!
      : null
  const peerZone =
    conversation.kind === 'direct' && peers.length === 1 ? people.timeZone(peers[0]!) : null
  const archived = Boolean(conversation.archived_at)
  const announcementsOnly = Boolean(conversation.managers_post) && !conversation.can_manage
  const member = Boolean(conversation.membership)

  const [unreadAfter, setUnreadAfter] = useState(() =>
    Object.fromEntries(
      thread.sources.map((source) => [source.conversation_id, source.last_read_seq]),
    ),
  )
  const readPositions = useRef<Record<string, number>>({})
  const pausedReads = useRef(new Set<string>())
  const acceptUnread = useCallback(
    ({ conversation_id: id, last_read_seq: seq }: Schemas['ReadStateOut']) => {
      pausedReads.current.add(id)
      delete readPositions.current[id]
      setUnreadAfter((current) => (current[id] === seq ? current : { ...current, [id]: seq }))
    },
    [],
  )
  const resumeReading = useCallback(() => pausedReads.current.clear(), [])
  const actions = useMessageActions(conversation, people.me, anchor, sourceKey, acceptUnread)
  useRealtime<Schemas['ReadStateOut']>('read.updated', (state) => {
    const source = thread.sources.find((item) => item.conversation_id === state.conversation_id)
    if (
      source &&
      state.last_read_seq <
        Math.max(source.last_read_seq ?? 0, readPositions.current[state.conversation_id] ?? 0)
    ) {
      acceptUnread(state)
    }
  })

  // A new link to a message: look for it again.
  const [linked, setLinked] = useState(timelineTarget)
  if (linked !== timelineTarget) {
    setLinked(timelineTarget)
    setPendingTarget(timelineTarget)
    setMissingTarget(false)
    if (timelineTarget) setTab('messages')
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
    (rootId: string) => {
      setProfile(null)
      void navigate(paths.messageThread(anchor, { split, reply: rootId }))
    },
    [navigate, anchor, split, setProfile],
  )
  useOpenAnswerThread(conversation.id, openThread)
  const say = useCallback((text: string) => notify({ title: text }), [notify])
  const linkTo = useCallback(
    (message: Pick<Message, 'id' | 'conversation_id' | 'thread_root_id'>) =>
      paths.messageThread(message.conversation_id, {
        split,
        reply: message.thread_root_id ?? undefined,
        message: message.id,
      }),
    [split],
  )
  const origin = useCallback(
    (message: Message) => {
      if (thread.sources.length < 2 || message.from_global) return undefined
      return thread.sources.find((item) => item.conversation_id === message.conversation_id)
        ?.workspace_name
    },
    [thread.sources],
  )
  const personName = useCallback(
    (id: string, name: string) =>
      id !== people.me && (
        <PersonProfileTrigger
          person={{ id, name }}
          onProfile={showProfile}
          className="min-w-0 cursor-pointer truncate text-left font-semibold text-fg hover:underline"
        >
          {name}
        </PersonProfileTrigger>
      ),
    [people.me, showProfile],
  )

  const workspaceFor = useCallback(
    (message: Message) => {
      const source = thread.sources.find(
        (source) => source.conversation_id === message.conversation_id,
      )
      return workspaces.find((entry) => entry.id === source?.workspace_id)
    },
    [thread.sources, workspaces],
  )
  const putBack = useCallback((markdown: string) => composer.current?.putBack(markdown), [])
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
      origin,
      workspaceFor,
      personName,
      readOnly: !thread.writable && !archived,
      putBack,
    }),
    [
      conversation,
      people,
      actions,
      channels,
      readable,
      savedIds,
      openThread,
      linkTo,
      say,
      origin,
      workspaceFor,
      personName,
      putBack,
      thread.writable,
      archived,
    ],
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

  const markRead = useCallback(
    (observed: Record<string, number>) => {
      if (!onScreen()) return
      const positions: Record<string, number> = {}
      for (const { conversation_id: id, last_read_seq } of thread.sources) {
        const seq = observed[id]
        if (
          !pausedReads.current.has(id) &&
          last_read_seq !== null &&
          seq !== undefined &&
          seq > Math.max(last_read_seq, readPositions.current[id] ?? 0)
        ) {
          positions[id] = seq
          readPositions.current[id] = seq
        }
      }
      if (!Object.keys(positions).length) return
      const allowRetry = () => {
        for (const [id, seq] of Object.entries(positions)) {
          if (readPositions.current[id] === seq) delete readPositions.current[id]
        }
      }
      void readGlobalMessages(anchor, positions).then(({ error }) => {
        if (error) allowRetry()
      }, allowRetry)
    },
    [anchor, thread.sources],
  )
  const loadedPositions = timeline.query.data?.positions
  const readToEnd = useCallback(() => {
    const seen = { ...loadedPositions }
    for (const message of items ?? []) {
      const id = message.conversation_id
      if (!message.outgoing) seen[id] = Math.max(seen[id] ?? 0, message.seq)
    }
    markRead(seen)
  }, [items, loadedPositions, markRead])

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
    if (!sourceKey.split(',').includes(message.conversation_id) || message.author_id === people.me)
      return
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
  useEffect(() => {
    if (!member || !thread.writable) queuedFiles.current = []
  }, [member, thread.writable])
  const dragging = useFileDrag({
    enabled: member && thread.writable,
    onDrop: ({ files }) => {
      setTab('messages')
      if (composer.current) composer.current.addFiles(files)
      else queuedFiles.current.push(...files)
    },
  })

  const composerBox = useRef<HTMLDivElement>(null)
  useEffect(() => {
    const element = composerBox.current
    if (!element) return
    const observer = new ResizeObserver(() => setComposerHeight(element.offsetHeight + 16))
    observer.observe(element)
    return () => observer.disconnect()
  }, [member, archived, thread.writable])

  const startEditing = useRef<((messageId: string) => void) | null>(null)
  const editLast = useCallback(() => {
    const mine = lastOwn(timeline.query.data, people.me)
    if (mine) startEditing.current?.(mine.id)
  }, [timeline.query.data, people.me])

  const showThread = Boolean(threadId)
  const closeThread = () => void navigate(paths.messageThread(anchor, { split }))
  const audience = audienceSentence(
    conversation,
    { project, level, memberCount: members.data?.length, people },
    t,
    tCommon,
  )

  const jumpTo = (message: Message) => {
    setTab('messages')
    void navigate(
      paths.messageThread(
        thread.sources.some((source) => source.conversation_id === message.conversation_id)
          ? anchor
          : message.conversation_id,
        { split, reply: message.thread_root_id ?? undefined, message: message.id },
      ),
    )
  }

  const intro = (
    <Intro conversation={conversation} title={title} audience={audience} people={people} />
  )

  const peer = peers.length === 1 ? { id: peers[0]!, name: title } : undefined
  const panelPerson = showThread ? null : profile
  useEffect(() => {
    if (!panelPerson) return
    const escape = (event: KeyboardEvent) => {
      if (event.key !== 'Escape' || event.defaultPrevented) return
      setProfile(null)
      event.preventDefault()
    }
    window.addEventListener('keydown', escape, true)
    return () => window.removeEventListener('keydown', escape, true)
  }, [panelPerson])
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
        global={{
          anchor,
          thread,
          onRead: () => {
            resumeReading()
            markRead(
              Object.fromEntries(
                thread.sources.map((source) => [source.conversation_id, source.last_seq]),
              ),
            )
          },
        }}
        onSearch={() => {
          setProfile(null)
          setSearching(true)
          if (showThread) closeThread()
        }}
      />
      <ConversationBar
        thread={thread}
        title={title}
        peer={peer}
        tab={tab}
        onTab={setTab}
        onProfile={showProfile}
      />
      <MergeExplanation
        key={thread.id}
        thread={thread}
        anchor={anchor}
        title={title}
        me={people.me}
      />
      <ToolPage className="relative min-h-0 flex-1">
        {tab !== 'messages' ? (
          <section
            aria-label={t(`view.tab.${tab}`)}
            className="min-h-0 min-w-0 flex-1 overflow-y-auto px-4 py-4 sm:px-5"
          >
            {tab === 'files' ? (
              <ConversationFiles
                anchor={anchor}
                sourceIds={thread.sources.map((source) => source.conversation_id)}
                split={split}
                people={people}
                onClose={() => setTab('messages')}
              />
            ) : (
              <PinnedMessages anchor={anchor} people={people} onJump={jumpTo} />
            )}
          </section>
        ) : null}
        <section
          aria-label={title}
          // Kept in place under another tab: the position, an edit and a draft stay as they were.
          inert={tab !== 'messages'}
          aria-hidden={tab !== 'messages' || undefined}
          className={cn(
            'flex min-h-0 min-w-0 flex-1 flex-col',
            tab === 'messages' ? 'relative' : 'invisible absolute inset-0',
          )}
        >
          <ConnectionNotice />
          {missingTarget ? (
            <p
              role="status"
              className="border-b border-glass-divider bg-glass-hover px-4 py-2 text-sm text-fg-muted sm:px-5"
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
              key={anchor}
              conversationId={anchor}
              timeline={timeline.query.data}
              context={context}
              unreadAfter={unreadAfter}
              joins={joins}
              loadOlder={timeline.loadOlder}
              loadNewer={timeline.loadNewer}
              loadLatest={timeline.loadLatest}
              target={pendingTarget}
              onTargetShown={() => {
                const message = timeline.query.data?.items.find((item) => item.id === pendingTarget)
                if (message && !message.withheld && !message.deleted_at) onTargetShown(message.id)
                setPendingTarget(null)
              }}
              start={intro}
              footer={
                <TypingLine
                  conversationId={conversation.id}
                  threadId={null}
                  people={people}
                  className="px-4 pl-16 sm:px-5 sm:pl-17"
                />
              }
              bottomInset={composerHeight}
              active={tab === 'messages'}
              onReadToEnd={readToEnd}
              onLeaveEnd={resumeReading}
              onJumpTo={(place) =>
                void findMessageAt(anchor, place === 'start' ? new Date(0) : place).then(
                  (id) => id && setPendingTarget(id),
                  (error: unknown) =>
                    notify({
                      tone: 'error',
                      title: t('days.failed'),
                      description: errorMessage(error),
                    }),
                )
              }
              onEscape={() => composer.current?.focus()}
              editRef={startEditing}
              label={t('list.label', { name: title })}
            />
          )}
          <div
            ref={composerBox}
            className="absolute inset-x-2 bottom-2 z-(--z-bar) sm:inset-x-5 sm:bottom-4"
          >
            <div>
              <EphemeralLines conversationId={conversation.id} me={people.me} className="mb-2" />
              <WaitingMessages conversations={[conversation.id, anchor]} className="mb-2" />
              {conversation.membership?.welcome_pending && conversation.welcome ? (
                <WelcomeCard conversation={conversation} />
              ) : null}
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
              ) : !thread.writable ? (
                <div
                  role="status"
                  className="flex items-center gap-2 rounded-xl glass px-4 py-3 text-sm text-fg-muted"
                >
                  <Lock aria-hidden className="size-4 shrink-0" />
                  {t('global.readOnly')}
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
              ) : announcementsOnly ? (
                <div
                  role="status"
                  className="flex items-center gap-2 rounded-xl glass px-4 py-3 text-sm text-fg-muted"
                >
                  <Megaphone aria-hidden className="size-4 shrink-0" />
                  {t('announcements.readOnly')}
                </div>
              ) : blockedPeer ? (
                <div
                  role="status"
                  className="flex flex-wrap items-center gap-3 glass rounded-xl px-4 py-3 text-sm text-fg-muted"
                >
                  <Ban aria-hidden className="size-4 shrink-0" />
                  <span className="min-w-0 flex-1">
                    {tBlocks('youBlocked', { name: blockedPeer.name })}
                  </span>
                  <Button
                    size="sm"
                    loading={unblocking.isPending}
                    onClick={() => unblocking.unblock(blockedPeer)}
                  >
                    {tBlocks('unblock')}
                  </Button>
                </div>
              ) : (
                <>
                  {peerZone ? (
                    <PeerClock name={people.name(peers[0]) ?? title} zone={peerZone} />
                  ) : null}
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
                      globalAnchor={conversation.kind === 'channel' ? undefined : anchor}
                      resolveAttachmentDestination={
                        thread.needs_destination ? resolveAttachmentDestination : undefined
                      }
                      mergedDraft={
                        conversation.kind === 'channel'
                          ? undefined
                          : {
                              key: mergedDraftKey(people.me, thread.draft_identity),
                              me: people.me,
                              sources: thread.sources.map((source) => source.conversation_id),
                              legacyKeys: [
                                legacyMergedDraftKey(
                                  people.me,
                                  thread.participants.map((person) => person.user_id),
                                ),
                                ...thread.draft_participant_sets.map((participants) =>
                                  legacyMergedDraftKey(people.me, participants),
                                ),
                                ...thread.draft_aliases.map((identity) =>
                                  mergedDraftKey(people.me, identity),
                                ),
                                ...thread.sources.map((source) =>
                                  mergedDraftKey(people.me, source.conversation_id),
                                ),
                              ],
                            }
                      }
                      people={people}
                      channels={channels}
                      placeholder={
                        conversation.kind === 'channel'
                          ? t('composer.placeholderChannel', { name: title })
                          : t('composer.placeholderDirect', { name: title })
                      }
                      readable={readable}
                      autoFocus={startsWriting && !threadId}
                      onEditLast={editLast}
                      handleRef={attachComposer}
                      onSend={(message) => actions.send(message)}
                      onSendWithAttachments={
                        conversation.kind === 'channel'
                          ? undefined
                          : async ({ body }, prepare, isCurrent) => {
                              const { result: message, previews } = await withGlobalAttachments(
                                anchor,
                                prepare,
                                (destination, attachmentIds) =>
                                  postGlobalMessage(anchor, {
                                    body,
                                    attachment_ids: attachmentIds,
                                    attachment_conversation_id: destination,
                                  }),
                              )
                              if (!isCurrent()) return
                              const current = queryClient.getQueryData<GlobalThread>(
                                globalKeys.thread(anchor),
                              )
                              if (
                                !current?.sources.some(
                                  (source) => source.conversation_id === message.conversation_id,
                                )
                              ) {
                                void queryClient.invalidateQueries({
                                  queryKey: globalKeys.thread(anchor),
                                })
                                return
                              }
                              for (const [id, url] of Object.entries(previews))
                                localPreviews.set(id, url)
                              applyMessage(queryClient, message)
                              expectAnswer(message)
                            }
                      }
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
                global={{ anchor, sourceKey, writable: thread.writable }}
                context={context}
                onClose={closeThread}
                onTargetShown={onTargetShown}
                target={target}
              />
            </Suspense>
          ) : null}
        </DockedPanel>
        <PersonProfile
          person={panelPerson}
          workspaceId={conversation.workspace_id}
          onClose={() => setProfile(null)}
        />
        <DockedPanel
          label={t('search.label')}
          open={searching && !showThread}
          onOpenChange={(open) => {
            if (!open) setSearching(false)
          }}
          className="overflow-y-hidden"
        >
          <SearchPanel
            anchor={anchor}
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
  const retention = useRetentionText(conversation.id)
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
        {[`${audience}.`, memory, retention].filter(Boolean).join(' ')}
      </p>
    </div>
  )
}
