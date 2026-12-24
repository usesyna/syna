import { Bookmark, CalendarClock, MessagesSquare } from 'lucide-react'
import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useLocation } from 'react-router'
import { useMe } from '@/api/hooks'
import type { Workspace } from '@/api/hooks'
import { Count } from '@/components/ui/Badge'
import { rowClasses } from '@/features/shell/Sidebar'
import {
  ArrangeMenu,
  roomForActions,
  useRowMenu,
  yieldsToActions,
} from '@/features/sidebar/ArrangeMenu'
import { useSidebarArrangement } from '@/features/sidebar/context'
import type { OrderedList } from '@/features/sidebar/context'
import { CONVERSATION_VIEW_KEYS } from '@/features/sidebar/layout'
import type { ConversationViewKey } from '@/features/sidebar/layout'
import { useSortable } from '@/features/sidebar/sortable'
import { cn } from '@/lib/cn'
import { paths } from '@/lib/paths'
import { useConversations } from '../api'
import { useDrafts } from '../composer/drafts'
import { openCount, useScheduled } from '../scheduled/api'

export const CONVERSATION_VIEW_ICONS: Record<ConversationViewKey, ReactNode> = {
  threads: <MessagesSquare aria-hidden />,
  saved: <Bookmark aria-hidden />,
  scheduled: <CalendarClock aria-hidden />,
}

/** Scheduled messages not sent yet: the count next to "Scheduled". */
export function useScheduledCount(workspaceId: string): number {
  return openCount(useScheduled(workspaceId).data)
}

/**
 * Threads, Saved and Scheduled at the top of Conversations, in the person's order and
 * without the ones they hid. Drafts and scheduled shows only while there is one or its page
 * is open: the draft being written on screen does not count, or typing would move the list.
 */
export function ConversationViews({ workspace }: { workspace: Workspace }) {
  const { pathname } = useLocation()
  const arranging = useSidebarArrangement()
  const scheduled = useScheduledCount(workspace.id)
  const me = useMe().data?.user.id
  const conversations = useConversations(workspace.id).data
  const kept = useDrafts()
  const drafts = Boolean(
    me &&
    kept
      .list(me)
      .some(
        ({ conversationId }) =>
          !pathname.includes(conversationId) &&
          conversations?.some((item) => item.id === conversationId),
      ),
  )
  const href = (view: ConversationViewKey) => paths.conversations(workspace.slug, view)
  const arranged = arranging?.arrangement.conversationViews
  const order = (arranged?.visible ?? CONVERSATION_VIEW_KEYS) as readonly ConversationViewKey[]
  const shown = order.filter(
    (view) => view !== 'scheduled' || scheduled > 0 || drafts || pathname === href('scheduled'),
  )
  // Moves count among the rows on screen: a Scheduled row that is not drawn is not stepped over.
  const list: OrderedList | undefined = arranged
    ? { order: arranged.order, visible: shown }
    : undefined
  return shown.map((view) => (
    <ViewRow
      key={view}
      view={view}
      list={list}
      href={href(view)}
      current={pathname === href(view)}
      count={view === 'scheduled' ? scheduled : 0}
    />
  ))
}

/** A view row: a link, dragged among the other views, with its "…" like a tool entry. */
function ViewRow({
  view,
  list,
  href,
  current,
  count,
}: {
  view: ConversationViewKey
  list: OrderedList | undefined
  href: string
  current: boolean
  count: number
}) {
  const { t } = useTranslation('conversations')
  const arranging = useSidebarArrangement()
  const menu = useRowMenu()
  const name = t(`${view}.title`)
  const sortable = useSortable({
    kind: 'conversationView',
    scope: 'conversationViews',
    id: view,
    label: name,
    enabled: Boolean(arranging?.canDrag && list),
    onMove: (key, placement, label) =>
      arranging?.place('conversationView', list!, key, placement, label),
  })
  return (
    <div
      className={cn('group/row relative min-w-0', sortable.indicator)}
      {...sortable.target}
      {...(arranging ? menu.rowProps : {})}
    >
      <Link
        to={href}
        aria-current={current ? 'page' : undefined}
        className={cn(rowClasses, arranging && roomForActions)}
        {...sortable.handle}
      >
        {CONVERSATION_VIEW_ICONS[view]}
        <span className="min-w-0 flex-1 truncate">{name}</span>
        {count > 0 ? (
          <span className={cn('inline-flex', arranging && yieldsToActions)}>
            <Count value={count} />
          </span>
        ) : null}
      </Link>
      {arranging && list ? (
        <ArrangeMenu
          open={menu.open}
          onOpenChange={menu.setOpen}
          kind="conversationView"
          list={list}
          id={view}
          name={name}
          hideAs="conversationView"
          touch={false}
        />
      ) : null}
    </div>
  )
}
