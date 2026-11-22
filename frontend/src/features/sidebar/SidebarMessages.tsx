import { Hash, Lock, MessagesSquare, Plus, Users } from 'lucide-react'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useLocation } from 'react-router'
import type { Workspace } from '@/api/hooks'
import { Avatar } from '@/components/ui/Avatar'
import { Count } from '@/components/ui/Badge'
import { Button, IconButton } from '@/components/ui/Button'
import { useGlobalConversations } from '@/features/conversations/global/api'
import { NewMessageDialog } from '@/features/conversations/manage/NewMessageDialog'
import { conversationTitle, peerOf } from '@/features/conversations/names'
import { rowClasses } from '@/features/shell/Sidebar'
import { WorkspaceScope } from '@/features/shell/WorkspaceScope'
import { cn } from '@/lib/cn'
import { paths } from '@/lib/paths'
import { useSectionCollapsed } from './collapsed'
import { ConversationsLoadError } from './ConversationsLoadError'
import { SectionToggle } from './SectionToggle'
import { useArrangeSlot } from './slot'

export function SidebarMessages({
  workspace,
  me,
  scope,
}: {
  workspace: Workspace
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
      <nav hidden={collapsed} id="sidebar-messages" aria-label={t('messages')}>
        <Link
          className={rowClasses}
          to={allMessages}
          aria-current={split && pathname.startsWith(allMessages) ? 'page' : undefined}
        >
          <MessagesSquare aria-hidden />
          <span className="flex-1">{t('allMessages')}</span>
          {unread > 0 && <Count value={unread} tone="accent" />}
        </Link>
        {list.isError && (
          <div className="px-2">
            <ConversationsLoadError retry={list.refetch} busy={list.isFetching} />
          </div>
        )}
        {rows.map(({ conversation: c, workspace_name, source_ids, unread_count }) => {
          const peer = peerOf(c, me)
          const ThreadIcon = c.kind === 'channel' ? (c.is_private ? Lock : Hash) : Users
          const name = conversationTitle(c, { me, name: () => undefined }, tc)
          return (
            <Link
              key={c.id}
              to={paths.messageThread(c.id)}
              title={c.kind === 'channel' ? workspace_name : undefined}
              aria-current={
                !split && selected && source_ids.includes(selected) ? 'page' : undefined
              }
              className={cn(rowClasses, unread_count > 0 && 'font-semibold text-fg')}
            >
              {peer ? (
                <Avatar name={name} userId={peer} size="xs" decorative />
              ) : (
                <ThreadIcon aria-hidden />
              )}
              <span className="flex-1 truncate">{name}</span>
              {unread_count > 0 && <Count value={unread_count} tone="accent" />}
            </Link>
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
