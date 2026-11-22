import { WorkspaceScope } from '@/features/shell/WorkspaceScope'
import { useWorkspaceLabel } from '@/features/shell/workspaceLabel'
import {
  ArrowDown,
  ArrowUp,
  ArrowUpToLine,
  Ellipsis,
  Hash,
  Lock,
  RotateCw,
  SquarePen,
  StarOff,
} from 'lucide-react'
import { useCallback, useState } from 'react'
import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useLocation } from 'react-router'
import type { Workspace } from '@/api/hooks'
import { useMe, useWorkspaces } from '@/api/hooks'
import type { PeopleDirectory } from '@/features/conversations/people'
import { Avatar } from '@/components/ui/Avatar'
import { Count } from '@/components/ui/Badge'
import { IconButton } from '@/components/ui/Button'
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from '@/components/ui/DropdownMenu'
import { iconSm } from '@/components/ui/icon'
import { Tooltip } from '@/components/ui/Tooltip'
import { useConversations } from '@/features/conversations/api'
import type { Conversation } from '@/features/conversations/api'
import { conversationTitle, othersOf } from '@/features/conversations/names'
import { usePeopleDirectory } from '@/features/conversations/people'
import { PresenceDot } from '@/features/conversations/presence/PresenceDot'
import { unreadOf } from '@/features/conversations/sidebar/groups'
import { LockKeyhole } from 'lucide-react'
import { PageIcon } from '@/features/pages/PageIcon'
import { pagePaths } from '@/features/pages/paths'
import { pageIdIn } from '@/features/pages/usePageActions'
import { rowClasses } from '@/features/shell/Sidebar'
import { BoardIcon } from '@/features/whiteboards/BoardIcon'
import { whiteboardIdIn, whiteboardPaths } from '@/features/whiteboards/paths'
import { cn } from '@/lib/cn'
import { paths } from '@/lib/paths'
import { roomForActions, rowActions, useRowMenu, yieldsToActions } from './ArrangeMenu'
import { useSidebarArrangement } from './context'
import { useFavouriteControls } from './FavouriteControls'
import { canStep } from './layout'
import type { Step } from './layout'
import { channelPlace, favouriteKey, placed, stepped } from './favourites'
import type { Favourite } from './favourites'
import { isProjectCurrent } from './places'
import { useSectionCollapsed } from './collapsed'
import { SectionToggle } from './SectionToggle'
import { useArrangeSlot } from './slot'
import { useSortable } from './sortable'

/**
 * The person's favourites: flat shortcuts, each drawn like the row it copies,
 * reordered by dragging or from its "…". The original stays where it is.
 */
export function FavouritesSection({
  workspace,
  visible,
}: {
  workspace: Workspace
  visible?: Favourite[]
}) {
  const { t } = useTranslation('sidebar')
  const { t: tConversations } = useTranslation('conversations')
  const favourites = useFavouriteControls()
  const slot = useArrangeSlot()
  const [message, setMessage] = useState('')
  const announce = useCallback((next: string) => {
    // Cleared first, so the same words are heard again.
    setMessage('')
    setTimeout(() => setMessage(next), 50)
  }, [])
  const [collapsed, toggleCollapsed] = useSectionCollapsed(workspace.id, 'favourites')
  const conversations = useConversations(workspace.id).data
  if (!favourites) return null
  const list = visible ?? favourites.list ?? []
  // Folded, the header still counts what waits in the favourite conversations.
  const heard = list.flatMap((item) => {
    if (item.kind !== 'conversation') return []
    const found = conversations?.find((entry) => entry.id === item.target_id)
    return found && unreadOf(found).unread && !found.membership?.muted ? [found] : []
  })
  const waiting = heard.reduce((sum, item) => sum + unreadOf(item).count, 0)

  return (
    <>
      <div
        {...slot?.rowProps}
        {...slot?.handle}
        className="group/row flex h-6.5 items-center justify-between gap-1 pr-1 pl-2 text-xs font-semibold text-fg-subtle"
      >
        <h2 className="flex min-w-0 flex-1">
          <SectionToggle
            collapsed={collapsed}
            onToggle={toggleCollapsed}
            controls="sidebar-section-favourites"
          >
            {t('favourites.title')}
          </SectionToggle>
        </h2>
        {collapsed && waiting > 0 ? (
          <Count
            value={waiting}
            tone="accent"
            aria-label={tConversations('sidebar.unreadCount', { count: waiting })}
          />
        ) : collapsed && heard.length > 0 ? (
          <span className="grid size-4 place-items-center">
            <span aria-hidden className="size-1.5 rounded-full bg-fg-muted" />
            <span className="sr-only">{t('favourites.unread')}</span>
          </span>
        ) : null}
        {slot?.menu}
      </div>
      <div id="sidebar-section-favourites" hidden={collapsed}>
        {favourites.failed ? (
          <div className="flex items-center gap-1 py-0.5 pr-1 pl-2 text-xs text-fg-subtle">
            <span className="min-w-0 flex-1">{t('favourites.loadFailed')}</span>
            <IconButton
              size="xs"
              label={t('menu.retry')}
              icon={<RotateCw aria-hidden className={iconSm} />}
              disabled={favourites.retrying}
              onClick={favourites.retry}
            />
          </div>
        ) : null}
        <nav aria-label={t('favourites.title')} className="grid gap-px">
          {list.map((item) => (
            <FavouriteRow
              key={favouriteKey(item)}
              item={item}
              list={list}
              workspace={workspace}
              announce={announce}
            />
          ))}
        </nav>
      </div>
      <div role="status" aria-live="polite" className="sr-only">
        {message}
      </div>
    </>
  )
}

interface Drawn {
  name: string
  icon: ReactNode
  href: string
  current: boolean
  /** What kind of thing it is, said to assistive technology. */
  kind: string
  /** Where it lives, in the tooltip. */
  where: string
  unread?: boolean
  muted?: boolean
  count?: number
  countLabel?: string
}

/** How a favourite is drawn: like its original row, from the freshest data at hand. */
function useDrawn(
  item: Favourite,
  workspace: Workspace,
  people: Pick<PeopleDirectory, 'me' | 'name'> & Partial<Pick<PeopleDirectory, 'presence'>>,
  conversation?: Conversation,
): Drawn {
  const { t } = useTranslation('sidebar')
  const { t: tPages } = useTranslation('pages')
  const { t: tBoards } = useTranslation('whiteboards')
  const { t: tConversations } = useTranslation('conversations')
  const { pathname } = useLocation()
  const workspaces = useWorkspaces()
  const ws = workspace.slug
  const project = item.project
  const trail = (title: string) => [project?.name, ...item.path, title].filter(Boolean).join(' / ')

  if (item.kind === 'project') {
    const href = paths.project(ws, project?.slug ?? '')
    return {
      name: item.title,
      icon: <Avatar name={item.title} icon={item.icon} size="xs" shape="square" decorative />,
      href,
      current: isProjectCurrent(pathname, href),
      kind: t('favourites.kinds.project'),
      where: t('favourites.kinds.project'),
    }
  }
  if (item.kind === 'page') {
    const name = item.title || tPages('untitled')
    const database = item.page_kind === 'database'
    return {
      name,
      icon: item.is_private ? (
        <LockKeyhole aria-label={tPages('privacy.private')} className="size-4 text-fg-subtle" />
      ) : (
        <PageIcon
          kind={item.page_kind ?? 'doc'}
          icon={item.icon}
          className="text-fg-subtle group-has-[a[aria-current=page]]/row:text-secondary-text"
        />
      ),
      href: pagePaths.page(ws, project?.slug ?? '', item.target_id),
      current: pageIdIn(pathname) === item.target_id,
      kind: t(database ? 'favourites.kinds.database' : 'favourites.kinds.page'),
      where: trail(name),
    }
  }
  if (item.kind === 'whiteboard') {
    const name = item.title || tBoards('untitled')
    return {
      name,
      icon: <BoardIcon icon={item.icon} />,
      href: whiteboardPaths.board(ws, project?.slug ?? '', item.target_id),
      current: whiteboardIdIn(pathname) === item.target_id,
      kind: t('favourites.kinds.whiteboard'),
      where: trail(name),
    }
  }

  // A conversation of another workspace opens there.
  const home = item.workspace_id
    ? workspaces.find((entry) => entry.id === item.workspace_id)
    : undefined
  const href = paths.conversation(home?.slug ?? ws, item.target_id)
  const elsewhere = home ? tConversations('elsewhere.in', { name: home.name }) : null
  const current = pathname === paths.messageThread(item.target_id)
  const channel = item.conversation_kind === 'channel'
  if (channel) {
    const name = item.title
    const { unread, count } = conversation ? unreadOf(conversation) : { unread: false, count: 0 }
    const isPrivate = conversation?.is_private ?? item.is_private
    return {
      name,
      // As wide as the other icons, so the titles line up.
      icon: (
        <span className="grid w-4 shrink-0 place-items-center text-fg-subtle">
          {isPrivate ? (
            <Lock aria-hidden className={iconSm} />
          ) : (
            <Hash aria-hidden className={iconSm} />
          )}
        </span>
      ),
      href,
      current,
      kind: t(isPrivate ? 'favourites.kinds.privateChannel' : 'favourites.kinds.channel'),
      where: elsewhere ? `${name} · ${elsewhere}` : channelPlace(project, name),
      unread,
      muted: conversation?.membership?.muted,
      count,
      countLabel: count ? tConversations('sidebar.unreadCount', { count }) : undefined,
    }
  }
  const others = conversation ? othersOf(conversation, people.me) : []
  const name = conversation ? conversationTitle(conversation, people, tConversations) : item.title
  const { unread, count } = conversation ? unreadOf(conversation) : { unread: false, count: 0 }
  const kind = t(
    item.conversation_kind === 'group' ? 'favourites.kinds.group' : 'favourites.kinds.direct',
  )
  return {
    name,
    icon:
      others.length === 1 ? (
        <span className="relative inline-flex">
          <Avatar name={name} userId={others[0]} size="xs" decorative />
          {home || !people.presence ? null : (
            <PresenceDot
              presence={people.presence(others[0]!)}
              className="absolute -right-0.5 -bottom-0.5 size-1.75"
            />
          )}
        </span>
      ) : others.length === 0 ? (
        <SquarePen aria-hidden className={iconSm} />
      ) : (
        <span className="grid size-4.5 place-items-center rounded-full bg-muted text-2xs font-bold text-fg-muted">
          {others.length + 1}
        </span>
      ),
    href,
    current,
    kind,
    where: elsewhere ? `${kind} · ${elsewhere}` : kind,
    unread,
    muted: conversation?.membership?.muted,
    count,
    countLabel: count ? tConversations('sidebar.unreadCount', { count }) : undefined,
  }
}

function FavouriteRow({
  item,
  list,
  workspace,
  announce,
}: {
  item: Favourite
  list: Favourite[]
  workspace: Workspace
  announce: (message: string) => void
}) {
  const { t } = useTranslation('sidebar')
  const favourites = useFavouriteControls()!
  const arranging = useSidebarArrangement()
  const menu = useRowMenu()
  const people = usePeopleDirectory()
  const conversations = useConversations(item.kind === 'conversation' ? workspace.id : undefined)
  const drawn = useDrawn(
    item,
    workspace,
    people,
    conversations.data?.find((c) => c.id === item.target_id),
  )
  const key = favouriteKey(item)
  const sortable = useSortable({
    kind: 'favourite',
    scope: 'favourites',
    id: key,
    label: drawn.name,
    enabled: Boolean(arranging?.canDrag),
    onMove: (moved, placement, label) => {
      favourites.reorder(placed(list, moved, placement))
      announce(t('announce.moved', { name: label }))
    },
  })
  const keys = list.map(favouriteKey)
  const move = (step: Step) => {
    const next = stepped(list, key, step)
    if (!next) return
    favourites.reorder(next)
    const words = {
      up: 'announce.movedUp',
      down: 'announce.movedDown',
      top: 'announce.movedTop',
    } as const
    announce(t(words[step], { name: drawn.name }))
  }
  const loud = drawn.unread && !drawn.muted

  return (
    <div
      className={cn('group/row relative min-w-0', sortable.indicator)}
      {...sortable.target}
      {...menu.rowProps}
    >
      <Tooltip content={drawn.where} side="right" align="start">
        <Link
          {...sortable.handle}
          to={drawn.href}
          aria-current={drawn.current ? 'page' : undefined}
          aria-label={[
            drawn.name,
            drawn.kind,
            drawn.countLabel ?? (drawn.unread ? t('favourites.unread') : ''),
          ]
            .filter(Boolean)
            .join(', ')}
          className={cn(
            rowClasses,
            roomForActions,
            loud && 'font-semibold text-fg [&>svg]:text-fg',
            drawn.muted && !drawn.current && 'opacity-60',
          )}
        >
          {drawn.icon}
          <span className="min-w-0 flex-1 truncate">{drawn.name}</span>
          {drawn.count && !drawn.muted ? (
            <span className={cn('inline-flex', yieldsToActions)}>
              <Count value={drawn.count} tone="accent" aria-hidden />
            </span>
          ) : null}
        </Link>
      </Tooltip>
      <span className={rowActions}>
        <DropdownMenu open={menu.open} onOpenChange={menu.setOpen}>
          <DropdownMenuTrigger asChild>
            <IconButton
              size="xs"
              label={t('menu.entry', { name: drawn.name })}
              icon={<Ellipsis aria-hidden className={iconSm} />}
              className="hover:not-disabled:bg-glass-hover active:not-disabled:bg-glass-active [@media(hover:none)]:text-fg-subtle/70"
            />
          </DropdownMenuTrigger>
          <DropdownMenuContent align="start" className="min-w-48">
            <DropdownMenuItem
              icon={<ArrowUp aria-hidden />}
              disabled={!canStep(keys, key, 'up')}
              onSelect={() => move('up')}
            >
              {t('menu.moveUp')}
            </DropdownMenuItem>
            <DropdownMenuItem
              icon={<ArrowDown aria-hidden />}
              disabled={!canStep(keys, key, 'down')}
              onSelect={() => move('down')}
            >
              {t('menu.moveDown')}
            </DropdownMenuItem>
            <DropdownMenuItem
              icon={<ArrowUpToLine aria-hidden />}
              disabled={!canStep(keys, key, 'top')}
              onSelect={() => move('top')}
            >
              {t('menu.moveTop')}
            </DropdownMenuItem>
            <DropdownMenuSeparator />
            <DropdownMenuItem
              icon={<StarOff aria-hidden />}
              onSelect={() => favourites.remove(item, drawn.name)}
            >
              {t('favourites.remove')}
            </DropdownMenuItem>
          </DropdownMenuContent>
        </DropdownMenu>
      </span>
    </div>
  )
}

export function MixedFavourites({
  items,
}: {
  items: { item: Favourite; workspace: Workspace; conversation?: Conversation }[]
}) {
  const { t } = useTranslation('sidebar')
  const [collapsed, toggle] = useSectionCollapsed('all', 'favourites')
  const slot = useArrangeSlot()
  return (
    <>
      <div
        {...slot?.rowProps}
        {...slot?.handle}
        className="group/row flex items-center gap-1 px-2 text-xs font-semibold text-fg-subtle"
      >
        <h2 className="flex-1">
          <SectionToggle collapsed={collapsed} onToggle={toggle} controls="mixed-favourites">
            {t('favourites.title')}
          </SectionToggle>
        </h2>
        {slot?.menu}
      </div>
      <nav hidden={collapsed} id="mixed-favourites" aria-label={t('favourites.title')}>
        {items.map(({ item, workspace, conversation }) => (
          <WorkspaceScope key={favouriteKey(item)} workspace={workspace}>
            <MixedFavourite item={item} workspace={workspace} conversation={conversation} />
          </WorkspaceScope>
        ))}
      </nav>
    </>
  )
}

export function MixedFavourite({
  item,
  workspace,
  conversation,
}: {
  item: Favourite
  workspace: Workspace
  conversation?: Conversation
}) {
  const { t } = useTranslation('sidebar')
  const me = useMe().data!.user.id
  const drawn = useDrawn(item, workspace, { me, name: () => undefined }, conversation)
  const label = useWorkspaceLabel()(workspace)
  return (
    <Link
      to={drawn.href}
      title={label}
      aria-current={drawn.current ? 'page' : undefined}
      aria-label={[
        drawn.name,
        drawn.kind,
        drawn.countLabel ?? (drawn.unread ? t('favourites.unread') : ''),
      ]
        .filter(Boolean)
        .join(', ')}
      className={cn(
        rowClasses,
        drawn.unread && !drawn.muted && 'font-semibold text-fg',
        drawn.muted && !drawn.current && 'opacity-60',
      )}
    >
      {drawn.icon}
      <span className="flex-1 truncate">{drawn.name}</span>
      {drawn.count && !drawn.muted ? <Count value={drawn.count} tone="accent" aria-hidden /> : null}
      <Avatar name={label} icon={workspace.icon} shape="square" size="xs" decorative />
    </Link>
  )
}
