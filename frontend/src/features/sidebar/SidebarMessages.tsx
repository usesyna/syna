import { ChevronRight, Hash, Lock, MessagesSquare, Plus, Users } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useLocation, useNavigate } from 'react-router'
import type { Workspace } from '@/api/hooks'
import { Avatar } from '@/components/ui/Avatar'
import { Count } from '@/components/ui/Badge'
import { Button, IconButton } from '@/components/ui/Button'
import { activeUntil } from '@/features/account/status/api'
import { PersonName } from '@/features/account/status/PersonStatus'
import { usePresence } from '@/features/conversations/api'
import { useGlobalConversations } from '@/features/conversations/global/api'
import { NewMessageDialog } from '@/features/conversations/manage/NewMessageDialog'
import { conversationTitle, peerOf } from '@/features/conversations/names'
import { PresenceDot } from '@/features/conversations/presence/PresenceDot'
import { useCollapsedSections } from '@/features/conversations/recent'
import { isGuest } from '@/features/guests/access'
import { useContacts } from '@/features/guests/api'
import { rowClasses } from '@/features/shell/Sidebar'
import { WorkspaceScope } from '@/features/shell/WorkspaceScope'
import { cn } from '@/lib/cn'
import { paths } from '@/lib/paths'
import { useSectionCollapsed } from './collapsed'
import { ConversationsLoadError } from './ConversationsLoadError'
import { SectionToggle } from './SectionToggle'
import { useArrangeSlot } from './slot'

export function AllMessagesLink({ unread }: { unread: number }) {
  const { t } = useTranslation('sidebar')
  const { pathname, search } = useLocation()
  const allMessages = paths.allMessages()
  const current =
    pathname === allMessages ||
    (pathname.startsWith(`${allMessages}/`) && new URLSearchParams(search).get('list') === '1')
  return (
    <Link className={rowClasses} to={allMessages} aria-current={current ? 'page' : undefined}>
      <MessagesSquare aria-hidden />
      <span className="flex-1">{t('allMessages')}</span>
      {unread > 0 && <Count value={unread} tone="accent" />}
    </Link>
  )
}

/**
 * ⌥↑ and ⌥↓ open the conversation above or below in the sidebar, with ⇧ the next one to read.
 * Only among conversations: elsewhere the same keys belong to the editor or the view.
 */
function useNeighbours(list: React.RefObject<HTMLElement | null>, active: boolean, split: boolean) {
  const navigate = useNavigate()
  useEffect(() => {
    if (!active) return
    const onKey = (event: KeyboardEvent) => {
      if (!event.altKey || event.metaKey || event.ctrlKey || event.defaultPrevented) return
      const step = { ArrowUp: -1, ArrowDown: 1 }[event.key]
      const target = event.target instanceof HTMLElement ? event.target : null
      if (!step || target?.closest('[role="dialog"],[role="menu"]')) return
      if (target?.closest('input,textarea,select,[contenteditable]')) {
        if (!target.closest('.syna-composer')) return
      }
      const links = [...(list.current?.querySelectorAll<HTMLElement>('[data-conversation]') ?? [])]
      const at = links.findIndex((link) => link.dataset.selected)
      const from = at < 0 && step < 0 ? links.length : at
      const ahead = step > 0 ? links.slice(from + 1) : links.slice(0, Math.max(from, 0)).reverse()
      const next = event.shiftKey ? ahead.find((link) => link.dataset.unread) : ahead[0]
      if (!links.length) return
      event.preventDefault()
      const id = next?.dataset.conversation
      if (!id) return
      next!.scrollIntoView({ block: 'nearest' })
      void navigate(paths.messageThread(id, { split }))
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [active, list, navigate, split])
}

export function SidebarMessages({
  workspace,
  workspaces = [],
  me,
  scope,
}: {
  workspace: Workspace
  workspaces?: Workspace[]
  me: string
  scope: string
}) {
  const { t } = useTranslation('sidebar')
  const { t: tc } = useTranslation('conversations')
  const { pathname, search } = useLocation()
  const allMessages = paths.allMessages()
  const split = pathname === allMessages || new URLSearchParams(search).get('list') === '1'
  const selected = pathname.startsWith('/messages/') ? pathname.split('/')[2] : undefined
  const slot = useArrangeSlot()
  const nav = useRef<HTMLElement>(null)
  useNeighbours(nav, pathname.startsWith(allMessages), split)
  const [collapsed, toggle] = useSectionCollapsed(scope, 'conversations')
  const [composing, setComposing] = useState(false)
  const list = useGlobalConversations({
    sidebar: true,
    workspace_id: scope === 'all' ? undefined : scope,
  })
  const rows = [
    ...new Map(
      list.data?.pages.flatMap((page) =>
        page.items.map((row) => [row.conversation.id, row] as const),
      ),
    ).values(),
  ]
  const unread = list.data?.pages[0]?.unread_total ?? 0
  const sections = useCollapsedSections(`all.${me}`)
  // Channels keep their place, by name; people come by who wrote last.
  const groups = {
    channel: rows
      .filter((row) => row.conversation.kind === 'channel')
      .sort((a, b) => (a.conversation.name ?? '').localeCompare(b.conversation.name ?? '')),
    direct: rows
      .filter((row) => row.conversation.kind !== 'channel')
      .sort((a, b) => b.activity_at.localeCompare(a.activity_at)),
  }
  const repeated = new Set(
    groups.channel
      .map((row) => row.conversation.name)
      .filter((name, index, names) => names.indexOf(name) !== index),
  )

  function renderRow({
    conversation: c,
    workspace_name,
    source_ids,
    unread_count,
  }: (typeof rows)[number]) {
    const peer = peerOf(c, me)
    const ThreadIcon = c.kind === 'channel' ? (c.is_private ? Lock : Hash) : Users
    const name = conversationTitle(c, { me, name: () => undefined }, tc)
    const home = workspaces.find((item) => item.id === c.workspace_id)
    // Two channels of the same name in two workspaces say which is which.
    const place = c.kind === 'channel' && repeated.has(c.name) ? workspace_name : null
    return (
      <Link
        key={c.id}
        to={paths.messageThread(c.id)}
        data-conversation={c.id}
        data-unread={unread_count > 0 || undefined}
        data-selected={(selected && source_ids.includes(selected)) || undefined}
        title={c.kind === 'channel' ? workspace_name : undefined}
        aria-label={[
          name,
          place,
          unread_count > 0 && tc('sidebar.unreadCount', { count: unread_count }),
        ]
          .filter(Boolean)
          .join(', ')}
        aria-current={!split && selected && source_ids.includes(selected) ? 'page' : undefined}
        className={cn(rowClasses, 'pl-6.5', unread_count > 0 && 'font-semibold text-fg')}
      >
        {peer && home ? (
          <DirectPeer userId={peer} name={name} workspace={home} />
        ) : (
          <>
            {peer ? (
              <Avatar name={name} userId={peer} size="xs" decorative />
            ) : (
              <ThreadIcon aria-hidden />
            )}
            <span className="min-w-0 flex-1 truncate">
              {name}
              {place && <span className="ml-1.5 text-xs font-normal text-fg-subtle">{place}</span>}
            </span>
          </>
        )}
        {unread_count > 0 && <Count value={unread_count} tone="accent" />}
      </Link>
    )
  }

  return (
    <>
      <div
        {...slot?.rowProps}
        {...slot?.handle}
        className="group/row flex items-center gap-1 px-2 text-xs font-semibold text-fg-subtle"
      >
        <h2 className="flex-1">
          <SectionToggle collapsed={collapsed} onToggle={toggle} controls="sidebar-messages">
            {t('messages')}
          </SectionToggle>
        </h2>
        {slot?.menu}
        {workspace.kind === 'company' && (
          <IconButton
            size="xs"
            label={tc('sidebar.newMessage')}
            icon={<Plus />}
            onClick={() => setComposing(true)}
          />
        )}
      </div>
      <nav ref={nav} hidden={collapsed} id="sidebar-messages" aria-label={t('messages')}>
        <AllMessagesLink unread={unread} />
        {list.isError && (
          <div className="px-2">
            <ConversationsLoadError retry={list.refetch} busy={list.isFetching} />
          </div>
        )}
        {(['channel', 'direct'] as const).map((kind) => {
          const shown = groups[kind]
          if (!shown.length) return null
          const folded = sections.isCollapsed(kind)
          const waiting = shown.reduce((sum, row) => sum + row.unread_count, 0)
          return (
            <section key={kind} aria-label={t(`messageKinds.${kind}`)}>
              <button
                type="button"
                aria-expanded={!folded}
                onClick={() => sections.toggle(kind)}
                className={cn(
                  rowClasses,
                  'mt-1 w-full cursor-pointer text-left text-xs text-fg-subtle',
                )}
              >
                <ChevronRight
                  aria-hidden
                  className={cn(
                    '-mr-0.75 -ml-0.5 size-3.5 transition-transform duration-(--duration-fast)',
                    !folded && 'rotate-90',
                  )}
                />
                <span className="min-w-0 flex-1 truncate">{t(`messageKinds.${kind}`)}</span>
                {folded && waiting > 0 && <Count value={waiting} tone="accent" />}
              </button>
              {folded ? null : <div className="grid gap-px">{shown.map(renderRow)}</div>}
            </section>
          )
        })}
        {list.hasNextPage && (
          <Button
            size="sm"
            variant="ghost"
            loading={list.isFetchingNextPage}
            onClick={() => void list.fetchNextPage()}
          >
            {tc('global.more')}
          </Button>
        )}
      </nav>
      {composing && (
        <WorkspaceScope workspace={workspace}>
          <NewMessageDialog workspace={workspace} onClose={() => setComposing(false)} />
        </WorkspaceScope>
      )}
    </>
  )
}

function DirectPeer({
  userId,
  name,
  workspace,
}: {
  userId: string
  name: string
  workspace: Workspace
}) {
  const guest = isGuest(workspace)
  const members = usePresence(guest ? undefined : workspace.id)
  const contacts = useContacts(guest ? workspace.id : undefined)
  const peer = (guest ? contacts.data : members.data)?.find((person) => person.user_id === userId)
  const status = peer?.status
  return (
    <>
      <span className="relative inline-flex">
        <Avatar name={name} userId={userId} size="xs" decorative />
        <PresenceDot
          presence={peer?.presence ?? 'offline'}
          paused={Boolean(activeUntil(peer?.notifications_paused_until))}
          className="absolute -right-0.5 -bottom-0.5 size-1.75"
        />
      </span>
      <PersonName
        name={name}
        status={status?.expires_at && !activeUntil(status.expires_at) ? null : status}
        className="flex-1"
      />
    </>
  )
}
