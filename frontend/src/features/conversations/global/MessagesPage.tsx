import { useIsBlocked } from '@/features/blocks/api'
import { ChevronLeft, Hash, Lock, PenSquare, Users } from 'lucide-react'
import { useEffect, useLayoutEffect, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useNavigate, useParams, useSearchParams } from 'react-router'
import { isApiError } from '@/api/client'
import { errorMessage } from '@/api/errors'
import { useMe, useWorkspaces } from '@/api/hooks'
import { LoadError } from '@/components/LoadError'
import { Avatar } from '@/components/ui/Avatar'
import { Count } from '@/components/ui/Badge'
import { Button, IconButton } from '@/components/ui/Button'
import { EmptyState } from '@/components/ui/EmptyState'
import { SearchField, Select } from '@/components/ui/Input'
import { Kbd } from '@/components/ui/Kbd'
import { SegmentedControl } from '@/components/ui/SegmentedControl'
import { useDebouncedValue } from '@/features/search/api'
import { NotFoundPage } from '@/features/shell/NotFoundPage'
import { WorkspaceScope } from '@/features/shell/WorkspaceScope'
import { TopBarSlot, usePageTitle } from '@/features/shell/WorkspaceContext'
import { useWorkspaceLabel } from '@/features/shell/workspaceLabel'
import { cn } from '@/lib/cn'
import { paths } from '@/lib/paths'
import { framed } from '@/lib/frame'
import { LIST_AND_CHAT, useLayout } from '@/lib/layout'
import { useMediaQuery } from '@/lib/useMediaQuery'
import { useToast } from '@/lib/toast'
import { useConversationDialogs } from '../manage/dialogs'
import { conversationTitle, peerOf } from '../names'
import { rememberConversation } from '../recent'
import { ConversationView } from '../view/ConversationView'
import { MessageListSkeleton } from '../view/MessageList'
import { formatMoment } from '../time'
import { useGlobalConversations, useGlobalThread, useMarkAllGlobalRead } from './api'
import type { GlobalRow, MessageKind } from './api'
import { moveMessageSelection } from './listNavigation'

export function MessagesPage() {
  const { t } = useTranslation('conversations')
  const { conversationId } = useParams()
  const [search] = useSearchParams()
  const layout = useLayout()
  const room = useMediaQuery(LIST_AND_CHAT)
  // The list or the conversation, one at a time.
  const alone = layout === 'phone' || (!room && !framed)
  // Where the sidebar is a strip of icons, the list is always beside the conversation.
  const split = !conversationId || search.get('list') === '1' || (layout === 'narrow' && !alone)
  const thread = useGlobalThread(conversationId)
  const workspaces = useWorkspaces()
  const home = workspaces.find((workspace) => workspace.id === thread.data?.target.workspace_id)

  const me = useMe().data!.user.id
  const conversation = thread.data?.target
  useEffect(() => {
    if (conversation) rememberConversation(conversation.workspace_id, conversation.id)
  }, [conversation])
  const title =
    conversation &&
    conversationTitle(
      conversation,
      {
        me,
        name: (id) => thread.data?.participants.find((person) => person.user_id === id)?.name,
      },
      t,
    )
  usePageTitle(
    ...(title
      ? [
          { label: t('global.title'), href: paths.allMessages() },
          conversation?.kind === 'channel' ? `#${title}` : title,
        ]
      : [t('global.title')]),
  )

  return (
    <div className="flex h-full min-h-0 overflow-hidden">
      {split && (
        <MessagesList
          conversationId={conversationId}
          selectedSources={thread.data?.sources.map((source) => source.conversation_id)}
          alone={alone}
          hidden={alone && Boolean(conversationId)}
        />
      )}
      <div
        className={cn('flex min-h-0 min-w-0 flex-1 flex-col', alone && !conversationId && 'hidden')}
      >
        {conversationId && alone && (
          <TopBarSlot slot="back">
            <Button asChild variant="ghost" className="-ml-1 w-9 px-0 pointer-coarse:w-11">
              <Link to={paths.allMessages()} aria-label={t('global.allMessages')} data-back>
                <ChevronLeft aria-hidden className="size-5" />
              </Link>
            </Button>
          </TopBarSlot>
        )}
        {!conversationId ? (
          <div className="grid flex-1 place-items-center p-6">
            <NothingOpen />
          </div>
        ) : thread.isPending ? (
          <MessageListSkeleton />
        ) : thread.isError && !isApiError(thread.error, 404) && !isApiError(thread.error, 403) ? (
          <div className="grid flex-1 place-items-center p-6">
            <LoadError error={thread.error} onRetry={() => void thread.refetch()} />
          </div>
        ) : thread.isError || !home ? (
          <NotFoundPage />
        ) : (
          <WorkspaceScope workspace={home} keepTitle>
            <ConversationView
              key={conversationId}
              conversation={thread.data.target}
              threadId={search.get('thread')}
              target={search.get('message')}
              global={{ anchor: conversationId, thread: thread.data, split }}
            />
          </WorkspaceScope>
        )}
      </div>
    </div>
  )
}

/** What waits for the person while no conversation is open. */
function NothingOpen() {
  const { t } = useTranslation('conversations')
  const dialogs = useConversationDialogs()
  const list = useGlobalConversations({ kind: 'all', unread_only: false })
  const stats = list.data?.pages[0]
  if (!stats) return null
  const waiting = stats.unread_total
  return (
    <EmptyState
      titleAs="h2"
      title={waiting ? t('global.waiting', { count: waiting }) : t('global.upToDate')}
      description={t('global.chooseHelp')}
      actions={
        <Button variant="primary" onClick={() => dialogs.open('direct')}>
          <PenSquare aria-hidden />
          {t('sidebar.newMessage')}
        </Button>
      }
    />
  )
}

function MessagesList({
  conversationId,
  selectedSources,
  hidden,
  alone,
}: {
  conversationId?: string
  selectedSources?: string[]
  hidden: boolean
  alone: boolean
}) {
  const { t, i18n } = useTranslation('conversations')
  const { t: tBlocks } = useTranslation('blocks')
  const isBlocked = useIsBlocked()
  const toast = useToast()
  const navigate = useNavigate()
  const me = useMe().data!.user.id
  const label = useWorkspaceLabel()
  const workspaces = useWorkspaces()
  const dialogs = useConversationDialogs()
  const [kind, setKind] = useState<MessageKind>('all')
  const [workspaceId, setWorkspaceId] = useState('')
  const [unread, setUnread] = useState(false)
  const [q, setQuery] = useState('')
  const [highlight, setHighlight] = useState<string | null>(null)
  const search = useRef<HTMLInputElement>(null)
  const root = useRef<HTMLElement>(null)
  const settled = useDebouncedValue(q.trim(), 180)
  const list = useGlobalConversations({
    kind,
    workspace_id: workspaceId || undefined,
    unread_only: unread,
    q: settled || undefined,
  })
  const markAll = useMarkAllGlobalRead()
  const stats = list.data?.pages[0]
  const unreadDirect = stats?.unread_direct ?? 0
  const unreadChannel = stats?.unread_channel ?? 0
  const counts = { all: unreadDirect + unreadChannel, direct: unreadDirect, channel: unreadChannel }
  const rows = [
    ...new Map(
      list.data?.pages.flatMap((page) =>
        page.items.map((row) => [row.conversation.id, row] as const),
      ),
    ).values(),
  ]
  const groups = [
    { label: t('global.unreadGroup'), rows: rows.filter((row) => row.unread_count > 0) },
    {
      label: t(rows.some((row) => row.unread_count > 0) ? 'global.rest' : 'global.recent'),
      rows: rows.filter((row) => !row.unread_count),
    },
  ]
  const markAllButton = (stats?.unread_total ?? 0) > 0 && (
    <Button
      size="xs"
      variant="ghost"
      loading={markAll.isPending}
      onClick={() =>
        markAll.mutate(undefined, {
          onError: (error) =>
            toast({
              tone: 'error',
              title: t('global.markAllFailed'),
              description: errorMessage(error),
            }),
        })
      }
    >
      {t('global.markAllRead')}
    </Button>
  )
  const ids = groups.flatMap((group) => group.rows.map((row) => row.conversation.id))
  const active = ids.find((id) => id === conversationId || selectedSources?.includes(id))

  useLayoutEffect(() => {
    const keyDown = (event: KeyboardEvent) => {
      const element = event.target instanceof HTMLElement ? event.target : document.activeElement
      const key = event.key.toLowerCase()
      if (
        event.defaultPrevented ||
        event.ctrlKey ||
        event.metaKey ||
        event.altKey ||
        element?.closest(
          '[role="dialog"],[role="menu"],input,textarea,select,[contenteditable],.syna-composer',
        )
      )
        return
      if (key === 'escape' && conversationId) {
        event.preventDefault()
        void navigate(paths.allMessages())
        return
      }
      if (hidden || !(element instanceof HTMLElement)) return
      const focusedRow = element.closest<HTMLAnchorElement>('[data-message-list-row]')
      if (key === 'j' || key === 'k') {
        const next = moveMessageSelection(
          ids,
          focusedRow?.dataset.messageListRow ?? highlight ?? active ?? null,
          key === 'j' ? 1 : -1,
        )
        if (!next) return
        event.preventDefault()
        setHighlight(next)
        root.current?.querySelector<HTMLElement>(`[data-message-list-row="${next}"]`)?.focus()
      } else if (key === 'enter' && !element.closest('a,button') && (highlight ?? ids[0])) {
        event.preventDefault()
        void navigate(
          paths.messageThread((highlight && ids.includes(highlight) ? highlight : ids[0])!, {
            split: true,
          }),
        )
      } else if (key === 'u') {
        event.preventDefault()
        setUnread((value) => !value)
        setHighlight(null)
      } else if (key === '/') {
        event.preventDefault()
        search.current?.focus()
      }
    }
    window.addEventListener('keydown', keyDown)
    return () => window.removeEventListener('keydown', keyDown)
  }, [active, conversationId, hidden, highlight, ids, navigate])

  function renderRow(row: GlobalRow) {
    const c = row.conversation
    const peer = peerOf(c, me)
    const Icon = c.kind === 'channel' ? (c.is_private ? Lock : Hash) : Users
    const name = conversationTitle(c, { me, name: () => undefined }, t)
    const title = c.kind === 'channel' ? `#${name}` : name
    return (
      <li key={c.id}>
        <Link
          data-message-list-row={c.id}
          aria-current={c.id === active ? 'page' : undefined}
          to={paths.messageThread(c.id, { split: true })}
          className={cn(
            'grid grid-cols-[auto_minmax(0,1fr)_auto] items-center gap-2 rounded-md px-2 py-2 hover:bg-glass-hover focus-visible:bg-glass-accent',
            c.id === active && 'bg-glass-accent',
          )}
        >
          {peer ? (
            <Avatar name={title} userId={peer} size="lg" decorative />
          ) : (
            <span className="grid size-8 place-items-center rounded-md bg-subtle text-fg-subtle">
              <Icon className="size-4" aria-hidden />
            </span>
          )}
          <span className="min-w-0">
            <span className={cn('block truncate text-sm', row.unread_count > 0 && 'font-semibold')}>
              {title}
            </span>
            {row.preview_kind && (
              <span
                className={cn(
                  'block truncate text-xs',
                  row.unread_count > 0 ? 'text-fg' : 'text-fg-muted',
                )}
              >
                {(c.kind === 'channel' || row.preview_author_id === me) && (
                  <span className="text-fg-subtle">
                    {row.preview_author_id === me
                      ? t('global.you')
                      : (row.preview_author?.split(' ')[0] ?? t('people.someone'))}
                    {': '}
                  </span>
                )}
                {(c.kind !== 'direct' && isBlocked(row.preview_author_id)
                  ? tBlocks('message')
                  : row.preview) ?? t(`global.preview.${row.preview_kind}`)}
              </span>
            )}
            {c.kind === 'channel' && (
              <span className="block truncate text-xs text-fg-subtle">
                {[row.workspace_name, row.project_name].filter(Boolean).join(' / ')}
              </span>
            )}
            {row.common_workspace_count > 0 && (
              <span className="block truncate text-xs text-fg-subtle">
                {t('global.commonCount', { count: row.common_workspace_count })}
              </span>
            )}
          </span>
          <span className="flex flex-col items-end gap-1 self-start pt-0.5 text-xs text-fg-subtle">
            <time dateTime={row.activity_at}>
              {formatMoment(row.activity_at, i18n.language, t)}
            </time>
            {row.unread_count > 0 && <Count value={row.unread_count} tone="accent" />}
          </span>
        </Link>
      </li>
    )
  }

  return (
    <aside
      ref={root}
      data-messages-list
      tabIndex={-1}
      aria-label={t('global.allMessages')}
      className={cn(
        'min-h-0 shrink-0 flex-col border-glass-divider bg-surface',
        alone ? 'w-full' : 'w-72 border-r lg:w-80 narrow:w-80',
        hidden ? 'hidden' : 'flex',
      )}
    >
      <div className="grid shrink-0 gap-2 border-b border-glass-divider p-3">
        <div className="flex items-center justify-between">
          <h1 className="flex flex-wrap items-baseline gap-x-2 font-display text-xl font-semibold tracking-heading">
            {t('global.title')}
            {stats && (
              <span className="font-sans text-xs font-medium tracking-normal text-fg-muted">
                {t('global.readCount', { count: stats.unread_total })}
              </span>
            )}
          </h1>
          <IconButton
            label={t('sidebar.newMessage')}
            icon={<PenSquare />}
            onClick={() => dialogs.open('direct')}
          />
        </div>
        <SearchField
          ref={search}
          label={t('global.search')}
          value={q}
          onValueChange={setQuery}
          placeholder={t('global.searchPlaceholder')}
          maxLength={80}
          shortcut={<Kbd>/</Kbd>}
        />
        <div className="flex">
          <SegmentedControl
            label={t('global.type')}
            value={kind}
            options={(['all', 'direct', 'channel'] as const).map((value) => ({
              value,
              label: (
                <>
                  {t(`global.tabs.${value}`)}
                  {counts[value] > 0 && <Count value={counts[value]} />}
                </>
              ),
            }))}
            onValueChange={(value) => {
              setKind(value)
              setHighlight(null)
            }}
          />
        </div>
        <div className="flex items-center justify-between gap-1">
          <label className="flex pointer-coarse:min-h-11 cursor-pointer items-center gap-2 text-xs text-fg-muted">
            <input
              type="checkbox"
              checked={unread}
              onChange={(event) => {
                setUnread(event.target.checked)
                setHighlight(null)
              }}
            />
            {t('global.unreadOnly')}
            <Kbd>U</Kbd>
          </label>
          {workspaces.length > 1 ? (
            <Select
              aria-label={t('global.spaceFilter')}
              className="ml-auto max-w-44 min-w-0"
              value={workspaceId}
              onChange={(event) => {
                setWorkspaceId(event.target.value)
                setHighlight(null)
              }}
            >
              <option value="">{t('global.everySpace')}</option>
              {workspaces.map((workspace) => (
                <option key={workspace.id} value={workspace.id}>
                  {label(workspace)}
                </option>
              ))}
            </Select>
          ) : null}
        </div>
        {!groups[0]!.rows.length && markAllButton}
      </div>
      <div className="min-h-0 flex-1 overflow-y-auto px-2 py-2" aria-busy={list.isPending}>
        {list.isError ? (
          <LoadError error={list.error} onRetry={() => void list.refetch()} />
        ) : !list.isPending && !rows.length ? (
          <EmptyState
            title={t('global.noResults')}
            description=""
            actions={
              kind !== 'all' || workspaceId || unread || q ? (
                <Button
                  size="sm"
                  onClick={() => {
                    setKind('all')
                    setWorkspaceId('')
                    setUnread(false)
                    setQuery('')
                  }}
                >
                  {t('global.clearFilters')}
                </Button>
              ) : undefined
            }
          />
        ) : (
          groups
            .filter((group) => group.rows.length > 0)
            .map((group) => (
              <section key={group.label} aria-label={group.label}>
                <div className="flex items-center justify-between gap-2 px-2 pt-2 pb-1">
                  <h2 className="text-xs font-semibold text-fg-subtle">{group.label}</h2>
                  {group === groups[0] && markAllButton}
                </div>
                <ul className="grid gap-0.5">{group.rows.map(renderRow)}</ul>
              </section>
            ))
        )}
        {list.hasNextPage && (
          <Button
            size="sm"
            variant="ghost"
            className="mt-2"
            loading={list.isFetchingNextPage}
            onClick={() => void list.fetchNextPage()}
          >
            {t('global.more')}
          </Button>
        )}
      </div>
    </aside>
  )
}
