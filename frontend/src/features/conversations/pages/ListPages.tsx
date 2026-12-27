import { useQueryClient } from '@tanstack/react-query'
import { Bookmark, BookmarkX, CheckCheck, Inbox, MessagesSquare } from 'lucide-react'
import { useMemo } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { useProjects } from '@/api/hooks'
import { LoadError } from '@/components/LoadError'
import { ListLoading } from '@/components/ListLoading'
import { Page } from '@/components/Page'
import { Button, IconButton } from '@/components/ui/Button'
import { EmptyState } from '@/components/ui/EmptyState'
import { useCurrentWorkspace, usePageTitle } from '@/features/shell/WorkspaceContext'
import { formatRelative } from '@/lib/format'
import { cn } from '@/lib/cn'
import { paths } from '@/lib/paths'
import {
  conversationKeys,
  markRead,
  patchConversation,
  setSaved,
  useConversations,
  useNotifications,
  useSavedMessages,
} from '../api'
import type { Message, SavedMessage } from '../api'
import { MessageBody } from '../message/MessageBody'
import { AuthorAvatar, AuthorName, authorOf } from '../message/author'
import { conversationTitle } from '../names'
import { useIsBlocked } from '@/features/blocks/api'
import { usePeopleDirectory } from '../people'
import type { PeopleDirectory } from '../people'
import { MessageReferencesProvider, targetsOf } from '../references'
import { unreadOf } from '../sidebar/ConversationsSection'
import { ConversationRows } from './ConversationRows'

export function useConversationName(people: PeopleDirectory) {
  const { t } = useTranslation('conversations')
  const workspace = useCurrentWorkspace()
  const list = useConversations(workspace.id).data
  return (id: string) => {
    const found = list?.find((item) => item.id === id)
    if (!found) return t('saved.elsewhere')
    const title = conversationTitle(found, people, t)
    return found.kind === 'channel' ? `#${title}` : title
  }
}

/** /c/unread: the conversations with something new, the ones waiting for the person first. */
export function UnreadPage() {
  const { t } = useTranslation('conversations')
  const workspace = useCurrentWorkspace()
  const people = usePeopleDirectory()
  const queryClient = useQueryClient()
  const conversations = useConversations(workspace.id)
  const projects = useProjects(workspace.id).data
  usePageTitle(
    { label: t('nav.title'), href: paths.conversations(workspace.slug) },
    t('unread.title'),
  )
  const unread = useMemo(
    () =>
      (conversations.data ?? [])
        .filter((item) => unreadOf(item).unread && !item.membership?.muted)
        .sort((a, b) => unreadOf(b).count - unreadOf(a).count),
    [conversations.data],
  )

  function readAll() {
    for (const conversation of unread) {
      patchConversation(queryClient, workspace.id, conversation.id, (current) =>
        current.membership
          ? { ...current, membership: { ...current.membership, unread_count: 0, mention_count: 0 } }
          : current,
      )
      void markRead(conversation.id).catch(() =>
        queryClient.invalidateQueries({ queryKey: conversationKeys.list(workspace.id) }),
      )
    }
  }

  return (
    <Page
      title={t('unread.title')}
      lead={t('unread.lead')}
      actions={
        unread.length ? (
          <Button onClick={readAll}>
            <CheckCheck aria-hidden className="size-4" />
            {t('unread.readAll')}
          </Button>
        ) : null
      }
    >
      {conversations.isPending ? (
        <ListLoading rows={4} />
      ) : conversations.isError ? (
        <LoadError error={conversations.error} onRetry={() => void conversations.refetch()} />
      ) : unread.length === 0 ? (
        <EmptyState
          icon={Inbox}
          title={t('unread.emptyTitle')}
          description={t('unread.emptyBody')}
        />
      ) : (
        <ConversationRows
          conversations={unread}
          people={people}
          projectName={(id) => projects?.find((project) => project.id === id)?.name}
        />
      )}
    </Page>
  )
}

/** /c/threads: the threads that replied to the person or mentioned them, unread ones first. */
export function ThreadsPage() {
  const { t, i18n } = useTranslation('conversations')
  const { t: tBlocks } = useTranslation('blocks')
  const isBlocked = useIsBlocked()
  const workspace = useCurrentWorkspace()
  const people = usePeopleDirectory()
  const notifications = useNotifications(workspace.id)
  const nameOf = useConversationName(people)
  usePageTitle(
    { label: t('nav.title'), href: paths.conversations(workspace.slug) },
    t('threads.title'),
  )

  const threads = useMemo(() => {
    const byRoot = new Map<
      string,
      { rootId: string; conversationId: string; latest: Message; unread: number; at: string }
    >()
    for (const item of notifications.data?.items ?? []) {
      const message = item.message
      const rootId = message?.thread_root_id
      if (!message || !rootId) continue
      const entry = byRoot.get(rootId)
      const unread = item.read_at ? 0 : 1
      if (!entry) {
        byRoot.set(rootId, {
          rootId,
          conversationId: item.conversation_id,
          latest: message,
          unread,
          at: item.created_at,
        })
      } else {
        entry.unread += unread
      }
    }
    return [...byRoot.values()].sort(
      (a, b) => Number(b.unread > 0) - Number(a.unread > 0) || b.at.localeCompare(a.at),
    )
  }, [notifications.data])

  return (
    <Page title={t('threads.title')} lead={t('threads.lead')}>
      {notifications.isPending ? (
        <ListLoading rows={4} />
      ) : notifications.isError ? (
        <LoadError error={notifications.error} onRetry={() => void notifications.refetch()} />
      ) : threads.length === 0 ? (
        <EmptyState
          icon={MessagesSquare}
          title={t('threads.emptyTitle')}
          description={t('threads.emptyBody')}
        />
      ) : (
        <MessageReferencesProvider
          workspace={workspace}
          targets={targetsOf(threads.map((thread) => thread.latest))}
        >
          <ul className="divide-y divide-border border-y border-border">
            {threads.map((thread) => (
              <li key={thread.rootId}>
                <Link
                  to={paths.messageThread(thread.conversationId, { reply: thread.rootId })}
                  className="grid gap-1 px-1 py-3 transition-colors duration-(--duration-fast) hover:bg-subtle"
                >
                  <span className="flex items-center gap-2 text-xs text-fg-subtle">
                    <span className={cn('truncate', thread.unread && 'font-semibold text-fg')}>
                      {nameOf(thread.conversationId)}
                    </span>
                    <span>{formatRelative(thread.at, i18n.language)}</span>
                    {thread.unread ? (
                      <span className="ml-auto inline-flex items-center gap-1.5 font-semibold text-accent-text">
                        <span aria-hidden className="size-1.5 rounded-full bg-accent" />
                        {t('threads.new', { count: thread.unread })}
                      </span>
                    ) : null}
                  </span>
                  <span className="flex items-start gap-2.5">
                    <AuthorAvatar author={authorOf(thread.latest, people, '?')} size="md" />
                    <span className="min-w-0 flex-1">
                      <AuthorName message={thread.latest} className="text-sm" />
                      {isBlocked(thread.latest.author_id) ? (
                        <span className="block text-sm text-fg-subtle">{tBlocks('message')}</span>
                      ) : thread.latest.body ? (
                        <MessageBody
                          body={thread.latest.body}
                          withheld={thread.latest.withheld}
                          me={people.me}
                          className="line-clamp-2 text-sm"
                        />
                      ) : null}
                    </span>
                  </span>
                </Link>
              </li>
            ))}
          </ul>
        </MessageReferencesProvider>
      )}
    </Page>
  )
}

/** /c/saved: what the person kept for later, newest saved first. */
export function SavedPage() {
  const { t, i18n } = useTranslation('conversations')
  const { t: tBlocks } = useTranslation('blocks')
  const isBlocked = useIsBlocked()
  const workspace = useCurrentWorkspace()
  const people = usePeopleDirectory()
  const queryClient = useQueryClient()
  const saved = useSavedMessages(workspace.id)
  const nameOf = useConversationName(people)
  usePageTitle(
    { label: t('nav.title'), href: paths.conversations(workspace.slug) },
    t('saved.title'),
  )

  function unsave(item: SavedMessage) {
    const key = conversationKeys.saved(workspace.id)
    const before = queryClient.getQueryData<SavedMessage[]>(key)
    queryClient.setQueryData<SavedMessage[]>(key, (list) =>
      list?.filter((entry) => entry.message.id !== item.message.id),
    )
    setSaved(item.message.id, false).catch(() => queryClient.setQueryData(key, before))
  }

  const href = (message: Message) =>
    paths.messageThread(message.conversation_id, {
      reply: message.thread_root_id ?? undefined,
      message: message.id,
    })

  return (
    <Page title={t('saved.title')} lead={t('saved.lead')}>
      {saved.isPending ? (
        <ListLoading rows={4} />
      ) : saved.isError ? (
        <LoadError error={saved.error} onRetry={() => void saved.refetch()} />
      ) : saved.data.length === 0 ? (
        <EmptyState
          icon={Bookmark}
          title={t('saved.emptyTitle')}
          description={t('saved.emptyBody')}
        />
      ) : (
        <MessageReferencesProvider
          workspace={workspace}
          targets={targetsOf(saved.data.map((item) => item.message))}
        >
          <ul className="divide-y divide-border border-y border-border">
            {saved.data.map((item) => (
              <li key={item.message.id} className="group/saved flex items-start gap-2">
                <Link
                  to={href(item.message)}
                  className="grid min-w-0 flex-1 gap-1 px-1 py-3 transition-colors duration-(--duration-fast) hover:bg-subtle"
                >
                  <span className="flex items-center gap-2 text-xs text-fg-subtle">
                    <span className="truncate">{nameOf(item.message.conversation_id)}</span>
                    <span>{formatRelative(item.message.created_at, i18n.language)}</span>
                  </span>
                  <span className="flex items-center gap-1.5">
                    <AuthorName message={item.message} className="text-sm" />
                  </span>
                  {isBlocked(item.message.author_id) ? (
                    <span className="text-sm text-fg-subtle">{tBlocks('message')}</span>
                  ) : item.message.body ? (
                    <MessageBody
                      body={item.message.body}
                      withheld={item.message.withheld}
                      me={people.me}
                      className="line-clamp-3 text-sm"
                    />
                  ) : (
                    <span className="text-sm text-fg-subtle italic">{t('message.deleted')}</span>
                  )}
                </Link>
                <IconButton
                  className="mt-2"
                  label={t('actions.unsave')}
                  icon={<BookmarkX aria-hidden />}
                  onClick={() => unsave(item)}
                />
              </li>
            ))}
          </ul>
        </MessageReferencesProvider>
      )}
    </Page>
  )
}
