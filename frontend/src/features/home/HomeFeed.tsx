import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import type { Workspace } from '@/api/hooks'
import { useRealtime } from '@/api/RealtimeProvider'
import { LoadError } from '@/components/LoadError'
import { ListLoading } from '@/components/ListLoading'
import { WorkspaceMark } from './WorkspaceMark'
import { useCaptureInbox } from '@/features/capture/api'
import { useInboxVisibility } from '@/features/inbox/visibility'
import { timeAgo } from '@/features/pages/time'
import { useWorkspaceLabel } from '@/features/shell/workspaceLabel'
import { WorkspaceScope } from '@/features/shell/WorkspaceScope'
import { MixedFavourite } from '@/features/sidebar/FavouritesSection'
import { ConversationsLoadError } from '@/features/sidebar/ConversationsLoadError'
import { favouriteKey } from '@/features/sidebar/favourites'
import { useSidebarData } from '@/features/sidebar/navigation'
import { homeFeedQuery } from './api'
import { Briefing } from './Briefing'
import { briefing, eventKey, homeItems, localDay } from './feed'
import type { Feed, HomeItem } from './feed'
import { HomeQueue, useHomeActions } from './HomeQueue'

function ItemLink({ item }: { item: HomeItem }) {
  const { t, i18n } = useTranslation('home')
  const label = useWorkspaceLabel()
  return (
    <Link
      data-navigation-intent
      to={item.href}
      className="flex min-w-0 items-start gap-2 rounded-sm py-2 text-sm hover:bg-subtle focus-visible:shadow-focus"
    >
      <div className="min-w-0">
        <div className="truncate font-medium">{item.title || t('recent.untitled')}</div>
        <div className="flex items-center gap-1.5 text-xs text-fg-subtle">
          <WorkspaceMark workspace={item.workspace} />
          <span className="truncate">
            {[label(item.workspace), item.place].filter(Boolean).join(' / ')}
          </span>
          <time className="shrink-0" dateTime={item.at}>
            {timeAgo(item.at, i18n.language)}
          </time>
        </div>
      </div>
    </Link>
  )
}

/** The key of the briefing among the person's snoozed Home items. */
const BRIEFING = 'briefing'

export function HomeFeed({
  spaces,
  workspaceId,
  userId,
}: {
  spaces: Workspace[]
  workspaceId?: string
  userId: string
}) {
  const { t } = useTranslation('home')
  const client = useQueryClient()
  const query = useQuery(homeFeedQuery(userId, workspaceId))
  // The briefing is personal: the workspace filter narrows only the queue, pages and favourites.
  const everywhere = useQuery(homeFeedQuery(userId))
  const refreshHome = () => void client.invalidateQueries({ queryKey: ['home', userId] })
  useRealtime('notification.created', refreshHome)
  useRealtime('notification.read', refreshHome)
  useRealtime('message.updated', refreshHome)
  useRealtime('comment.updated', refreshHome)
  // A deleted message or comment leaves the cached feeds at once, before they reload.
  async function forget(gone: (n: Feed['mentions'][number]) => boolean) {
    await client.cancelQueries({ queryKey: ['home', userId] })
    client.setQueriesData<Feed>({ queryKey: ['home', userId] }, (feed) =>
      feed
        ? {
            ...feed,
            mentions: feed.mentions.filter((n) => !gone(n)),
            replies: feed.replies.filter((n) => !gone(n)),
          }
        : feed,
    )
    refreshHome()
  }
  useRealtime<{ message_id: string }>(
    'message.deleted',
    ({ message_id }) =>
      void forget((n) => n.target.type === 'message' && n.target.id === message_id),
  )
  useRealtime<{ comment_id: string | null }>(
    'comment.deleted',
    ({ comment_id }) =>
      void forget((n) => n.target.type === 'comment' && n.target.id === comment_id),
  )
  useRealtime<{ thread_id: string }>(
    'comment_thread.deleted',
    ({ thread_id }) => void forget((n) => n.target.type === 'comment' && n.thread_id === thread_id),
  )
  const inbox = useCaptureInbox()
  const selected = spaces.filter((w) => !workspaceId || w.id === workspaceId)
  const personal = selected.some((w) => w.kind === 'personal')
  const { navigation: favourites, live } = useSidebarData(userId, workspaceId)
  const stars = (favourites.data?.favourites ?? []).flatMap((item) => {
    const workspace = selected.find((w) => w.id === item.workspace_id)
    if (!workspace) return []
    const conversation =
      item.kind === 'conversation'
        ? live.data?.conversations.find((c) => c.id === item.target_id)
        : undefined
    if (item.kind === 'conversation' && item.conversation_kind !== 'channel' && !conversation)
      return []
    return [{ item, workspace, conversation }]
  })
  const [expanded, setExpanded] = useState(false)
  const [briefExpanded, setBriefExpanded] = useState(false)
  // The briefing hides until tomorrow through the same per-person store as snoozed items.
  const { hidden: snoozed, hide, today } = useInboxVisibility(userId)
  const actions = useHomeActions(userId)
  const queries = [query, ...(personal ? [inbox] : []), favourites]
  const failed = queries.find((q) => q.isError)
  const refresh = () =>
    [...queries, live, ...(workspaceId ? [everywhere] : [])].forEach((q) => void q.refetch())
  if (failed) return <LoadError error={failed.error} onRetry={refresh} />
  if (!query.data || queries.some((q) => q.isPending)) return <ListLoading rows={4} />
  const { recent, queue } = homeItems(query.data, selected, personal ? (inbox.data ?? []) : [])
  // A retry of a failed briefing shows it loading again, not still failed.
  const status = everywhere.data
    ? 'ready'
    : everywhere.isError && !everywhere.isFetching
      ? 'error'
      : 'loading'
  const brief = everywhere.data
    ? briefing(homeItems(everywhere.data, spaces, []), today, snoozed, briefExpanded)
    : undefined
  const groups = brief?.groups ?? []
  const hidden = BRIEFING in snoozed
  const tomorrow = new Date()
  tomorrow.setDate(tomorrow.getDate() + 1)
  return (
    <>
      <Briefing
        status={status}
        groups={groups}
        total={brief?.total ?? 0}
        today={today}
        workspaces={new Set(groups.flatMap(([, items]) => items.map((i) => i.workspace.id))).size}
        updatedAt={everywhere.dataUpdatedAt}
        expanded={briefExpanded}
        onExpand={() => setBriefExpanded(!briefExpanded)}
        hidden={hidden}
        onHide={() => hide(BRIEFING, localDay(tomorrow))}
        onRestore={() => hide(BRIEFING)}
        refresh={refresh}
        busy={everywhere.isFetching || live.isFetching || queries.some((q) => q.isFetching)}
        actions={actions}
      />
      <HomeQueue
        items={
          status === 'ready' && !hidden && brief
            ? queue.filter((item) => !brief.keys.has(eventKey(item)))
            : queue
        }
        userId={userId}
        expanded={expanded}
        onExpand={() => setExpanded(!expanded)}
        actions={actions}
      />
      <div className="grid gap-7 sm:grid-cols-2">
        <section aria-labelledby="home-recent" className="min-w-0">
          <h2 id="home-recent" className="font-display text-lg font-semibold">
            {t('recent.title')}
          </h2>
          {recent.length ? (
            <ul className="mt-2 divide-y divide-border">
              {recent.map((item) => (
                <li key={item.id}>
                  <ItemLink item={item} />
                </li>
              ))}
            </ul>
          ) : (
            <p className="mt-2 text-sm text-fg-muted">{t('feed.noRecent')}</p>
          )}
        </section>
        <section aria-labelledby="home-stars" className="min-w-0">
          <h2 id="home-stars" className="font-display text-lg font-semibold">
            {t('feed.favourites')}
          </h2>
          {live.isError && (
            <ConversationsLoadError retry={() => void live.refetch()} busy={live.isFetching} />
          )}
          {stars.length > 0 && (
            <ul className="mt-2 divide-y divide-border">
              {stars.map(({ item, workspace, conversation }) => (
                <li key={favouriteKey(item)}>
                  <WorkspaceScope workspace={workspace}>
                    <MixedFavourite item={item} workspace={workspace} conversation={conversation} />
                  </WorkspaceScope>
                </li>
              ))}
            </ul>
          )}
          {!stars.length && live.isSuccess && (
            <p className="mt-2 text-sm text-fg-muted">{t('feed.noFavourites')}</p>
          )}
        </section>
      </div>
    </>
  )
}
