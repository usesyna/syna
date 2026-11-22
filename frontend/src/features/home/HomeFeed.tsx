import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { RefreshCw, ShieldCheck } from 'lucide-react'
import { api, unwrap } from '@/api/client'
import type { Workspace } from '@/api/hooks'
import { useRealtime } from '@/api/RealtimeProvider'
import { LoadError } from '@/components/LoadError'
import { ListLoading } from '@/components/ListLoading'
import { WorkspaceMark } from './WorkspaceMark'
import { Badge } from '@/components/ui/Badge'
import { Button } from '@/components/ui/Button'
import { useCaptureInbox } from '@/features/capture/api'
import { timeAgo } from '@/features/pages/time'
import { useWorkspaceLabel } from '@/features/shell/workspaceLabel'
import { WorkspaceScope } from '@/features/shell/WorkspaceScope'
import { MixedFavourite } from '@/features/sidebar/FavouritesSection'
import { ConversationsLoadError } from '@/features/sidebar/ConversationsLoadError'
import { favouriteKey } from '@/features/sidebar/favourites'
import { useSidebarData } from '@/features/sidebar/navigation'
import { homeItems } from './feed'
import type { HomeItem } from './feed'
import { HomeQueue } from './HomeQueue'

function ItemLink({ item, numbered }: { item: HomeItem; numbered?: number }) {
  const { t, i18n } = useTranslation('home')
  const label = useWorkspaceLabel()
  return (
    <Link
      data-navigation-intent
      to={item.href}
      className="flex min-w-0 items-start gap-2 rounded-sm py-2 text-sm hover:bg-subtle focus-visible:shadow-focus"
    >
      {numbered ? (
        <span className="rounded-xs bg-secondary-soft px-1 text-xs text-secondary-text">
          {numbered}
        </span>
      ) : null}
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

function Briefing({
  items,
  refresh,
  busy,
  updatedAt,
}: {
  items: HomeItem[]
  refresh: () => void
  busy: boolean
  updatedAt: number
}) {
  const { t, i18n } = useTranslation('home')
  const label = useWorkspaceLabel()
  // Cite the most recent source from up to three workspaces.
  const seen = new Set<string>()
  const sources = items
    .filter((item) => {
      if (seen.has(item.workspace.id)) return false
      seen.add(item.workspace.id)
      return true
    })
    .slice(0, 3)
  return (
    <section aria-labelledby="home-brief" className="border-y border-border py-5">
      <header className="flex flex-wrap items-center gap-2">
        <h2 id="home-brief" className="font-display text-lg font-semibold">
          {t('feed.brief')}
        </h2>
        {sources.length > 0 && <Badge tone="auto">{t('feed.automatic')}</Badge>}
        <time
          dateTime={new Date(updatedAt).toISOString()}
          className="ml-auto text-xs text-fg-subtle"
        >
          {new Intl.DateTimeFormat(i18n.language, {
            month: 'short',
            day: 'numeric',
            hour: 'numeric',
            minute: '2-digit',
          }).format(updatedAt)}
        </time>
      </header>
      {sources.length ? (
        <>
          <p className="my-3 leading-relaxed">
            {sources.map((s, i) => (
              <span key={s.id}>
                {t(`brief.${s.kind}`, {
                  workspace: label(s.workspace),
                  title:
                    (s.title.length > 160 ? s.title.slice(0, 160) + '…' : s.title) ||
                    t('recent.untitled'),
                })}{' '}
                <Link
                  data-navigation-intent
                  to={s.href}
                  aria-label={t('feed.source', { n: i + 1 })}
                  className="rounded-xs bg-secondary-soft px-1 align-super text-xs text-secondary-text"
                >
                  {i + 1}
                </Link>{' '}
              </span>
            ))}
          </p>
          <ol className="grid gap-x-5 sm:grid-cols-2">
            {sources.map((item, i) => (
              <li key={item.id}>
                <ItemLink item={item} numbered={i + 1} />
              </li>
            ))}
          </ol>
        </>
      ) : (
        <p className="my-3 text-sm text-fg-muted">{t('feed.noBrief')}</p>
      )}
      <footer className="mt-2 flex items-center gap-2 border-t border-border pt-2 text-xs text-fg-subtle">
        <ShieldCheck aria-hidden className="size-4" />
        <span className="flex-1">{t('feed.sources', { count: sources.length })}</span>
        <Button size="xs" variant="ghost" disabled={busy} onClick={refresh}>
          <RefreshCw aria-hidden />
          {t('feed.refresh')}
        </Button>
      </footer>
    </section>
  )
}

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
  const query = useQuery({
    queryKey: ['home', userId, workspaceId ?? 'all'],
    staleTime: 15_000,
    queryFn: () =>
      unwrap(api.GET('/api/v1/me/home', { params: { query: { workspace_id: workspaceId } } })),
  })
  const refreshHome = () => void client.invalidateQueries({ queryKey: ['home', userId] })
  useRealtime('notification.created', refreshHome)
  useRealtime('notification.read', refreshHome)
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
  const queries = [query, ...(personal ? [inbox] : []), favourites]
  const failed = queries.find((q) => q.isError)
  const refresh = () => [...queries, live].forEach((q) => void q.refetch())
  if (failed) return <LoadError error={failed.error} onRetry={refresh} />
  if (!query.data || queries.some((q) => q.isPending)) return <ListLoading rows={4} />
  const { recent, queue } = homeItems(query.data, selected, personal ? (inbox.data ?? []) : [])
  const sources = [...queue, ...recent].sort((a, b) => b.at.localeCompare(a.at))
  return (
    <>
      <Briefing
        updatedAt={Math.max(query.dataUpdatedAt, personal ? inbox.dataUpdatedAt : 0)}
        items={sources}
        refresh={refresh}
        busy={live.isFetching || queries.some((q) => q.isFetching)}
      />
      <HomeQueue
        items={queue}
        userId={userId}
        expanded={expanded}
        onExpand={() => setExpanded(!expanded)}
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
