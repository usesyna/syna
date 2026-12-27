import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import type { Workspace } from '@/api/hooks'
import { LoadError } from '@/components/LoadError'
import { ListLoading } from '@/components/ListLoading'
import { WorkspaceMark } from './WorkspaceMark'
import { useCaptureInbox } from '@/features/capture/api'
import { useInboxVisibility } from '@/features/inbox/visibility'
import { useNotificationSettings } from '@/features/notifications/api'
import { timeAgo } from '@/features/pages/time'
import { useWorkspaceLabel } from '@/features/shell/workspaceLabel'
import { WorkspaceScope } from '@/features/shell/WorkspaceScope'
import { MixedFavourite } from '@/features/sidebar/FavouritesSection'
import { ConversationsLoadError } from '@/features/sidebar/ConversationsLoadError'
import { favouriteKey } from '@/features/sidebar/favourites'
import { sidebarSectionQuery, useSidebarData } from '@/features/sidebar/navigation'
import { homeFeedQuery } from './api'
import { Briefing } from './Briefing'
import { briefing, covered, eventKey, homeItems, localDay } from './feed'
import type { HomeItem } from './feed'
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
  const query = useQuery(homeFeedQuery(userId, workspaceId))
  // What the person chose about the briefing: until it is read, the briefing lists nothing.
  const settings = useNotificationSettings()
  const shown = settings.isError || (settings.data?.briefing_enabled ?? true)
  // The briefing hides until tomorrow through the same per-person store as snoozed items.
  const { hidden: snoozed, hide, today } = useInboxVisibility(userId)
  const hidden = BRIEFING in snoozed
  // The briefing is personal: the workspace filter narrows only the queue, pages and favourites.
  // It waits for them, which the person looks at first, and is read only where it is listed.
  const briefed = !workspaceId || (query.isFetched && !settings.isPending && shown && !hidden)
  const everywhere = useQuery({ ...homeFeedQuery(userId), enabled: briefed })
  const inbox = useCaptureInbox()
  const selected = spaces.filter((w) => !workspaceId || w.id === workspaceId)
  const personal = selected.some((w) => w.kind === 'personal')
  const { navigation: favourites, live } = useSidebarData(userId, workspaceId)
  const hiddenProjects = settings.data?.briefing_hidden_projects ?? []
  // Every project of the person, to tell a briefing they left with no project from a quiet day.
  const everyProject = useQuery({
    ...sidebarSectionQuery('navigation', userId),
    enabled: hiddenProjects.length > 0,
  })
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
  // A Home left open overnight asks for the new day's feed when the local date changes.
  const client = useQueryClient()
  const day = useRef(today)
  useEffect(() => {
    if (day.current === today) return
    day.current = today
    // A request still on its way began yesterday: its answer must not settle the new day's feed.
    const key = ['home', userId]
    void client
      .cancelQueries({ queryKey: key })
      .then(() => client.invalidateQueries({ queryKey: key }))
  }, [client, today, userId])
  const actions = useHomeActions(userId)
  const queries = [query, ...(personal ? [inbox] : []), favourites]
  const failed = queries.find((q) => q.isError)
  const refresh = () =>
    [...queries, live, settings, ...(workspaceId && briefed ? [everywhere] : [])].forEach(
      (q) => void q.refetch(),
    )
  if (failed) return <LoadError error={failed.error} onRetry={refresh} />
  if (!query.data || queries.some((q) => q.isPending)) return <ListLoading rows={4} />
  const { recent, queue } = homeItems(query.data, selected, personal ? (inbox.data ?? []) : [])
  // A failed refresh keeps the last feed or choices, which are no longer current: the error
  // wins. A retry of a failed briefing shows it loading again, not still failed. Without the
  // person's current choices it cannot tell what to leave out, or whether to show at all:
  // it shows with its retry and lists nothing.
  const failing = everywhere.isError
    ? everywhere
    : settings.isError || !settings.data
      ? settings
      : undefined
  const status = failing?.isError
    ? failing.isFetching
      ? 'loading'
      : 'error'
    : everywhere.data && settings.data
      ? 'ready'
      : 'loading'
  const brief =
    everywhere.data && shown && status === 'ready'
      ? briefing(
          covered(homeItems(everywhere.data, spaces, []), hiddenProjects),
          today,
          snoozed,
          briefExpanded,
        )
      : undefined
  const groups = brief?.groups ?? []
  const projects = everyProject.data?.projects ?? []
  const noProjects =
    hiddenProjects.length > 0 &&
    projects.length > 0 &&
    projects.every((project) => hiddenProjects.includes(project.id))
  const tomorrow = new Date()
  tomorrow.setDate(tomorrow.getDate() + 1)
  return (
    <>
      {shown && (
        <Briefing
          userId={userId}
          status={status}
          groups={groups}
          listed={brief?.listed ?? new Map()}
          snoozed={brief?.snoozed ?? []}
          total={brief?.total ?? 0}
          noProjects={noProjects}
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
      )}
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
