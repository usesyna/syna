import { Hash, Lock, MessagesSquare, Plus, Users } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { Link, useLocation } from 'react-router'
import type { Workspace } from '@/api/hooks'
import { Avatar } from '@/components/ui/Avatar'
import { Count } from '@/components/ui/Badge'
import { IconButton } from '@/components/ui/Button'
import { activeUntil } from '@/features/account/status/api'
import { PersonName } from '@/features/account/status/PersonStatus'
import { usePresence } from '@/features/conversations/api'
import { conversationTitle, peerOf } from '@/features/conversations/names'
import { PresenceDot } from '@/features/conversations/presence/PresenceDot'
import { isGuest } from '@/features/guests/access'
import { useContacts } from '@/features/guests/api'
import { useState } from 'react'
import { WorkspaceScope } from '@/features/shell/WorkspaceScope'
import { NewMessageDialog } from '@/features/conversations/manage/NewMessageDialog'
import { rowClasses } from '@/features/shell/Sidebar'
import { useWorkspaceLabel } from '@/features/shell/workspaceLabel'
import { cn } from '@/lib/cn'
import { paths } from '@/lib/paths'
import { useSectionCollapsed } from './collapsed'
import { ConversationsLoadError } from './ConversationsLoadError'
import { SectionToggle } from './SectionToggle'
import { useArrangeSlot } from './slot'
import type { useSidebarContents } from './navigation'

export function SidebarMessages({
  contents,
  workspace,
  me,
  scope,
}: {
  contents: ReturnType<typeof useSidebarContents>
  workspace: Workspace
  me: string
  scope: string
}) {
  const { t } = useTranslation('sidebar')
  const { t: tc } = useTranslation('conversations')
  const label = useWorkspaceLabel()
  const { pathname, search } = useLocation()
  const allMessages = paths.allMessages(workspace.slug)
  const slot = useArrangeSlot()
  const [collapsed, toggle] = useSectionCollapsed(scope, 'conversations')
  const [composing, setComposing] = useState(false)
  const waiting = contents.threads.filter((thread) => thread.unread > 0).length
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
        {contents.conversationsError && (
          <div className="px-2">
            <ConversationsLoadError
              retry={contents.retryConversations}
              busy={contents.conversationsFetching}
            />
          </div>
        )}
        <Link
          className={rowClasses}
          to={allMessages}
          aria-current={pathname + search === allMessages ? 'page' : undefined}
        >
          <MessagesSquare aria-hidden />
          <span className="flex-1">{t('allMessages')}</span>
          {waiting > 0 && <Count value={waiting} />}
        </Link>
        {contents.threads.map(({ conversation: c, workspace: w, common, favourite, unread }) => {
          const href = paths.conversation(w.slug, c.id)
          const current = pathname === href || pathname.startsWith(href + '/')
          if (!current && !favourite && !unread) return null
          const peer = c.kind === 'channel' ? undefined : peerOf(c, me)
          const ThreadIcon = c.kind === 'channel' ? (c.is_private ? Lock : Hash) : Users
          const name = conversationTitle(
            c,
            {
              me,
              name: (id) => contents.directories.get(w.id)?.find((p) => p.user_id === id)?.name,
            },
            tc,
          )
          const title =
            c.kind === 'channel' ? label(w) : t('inCommon', { names: common.map(label).join(', ') })
          return (
            <Link
              key={c.id}
              to={href}
              title={title}
              aria-current={current ? 'page' : undefined}
              className={cn(rowClasses, unread && 'font-semibold text-fg')}
            >
              {peer ? (
                <DirectPeer userId={peer} name={name} workspace={w} />
              ) : (
                <>
                  <ThreadIcon aria-hidden />
                  <span className="flex-1 truncate">{name}</span>
                </>
              )}
              {scope === 'all' && c.kind === 'channel' && (
                <Avatar name={label(w)} icon={w.icon} size="xs" shape="square" decorative />
              )}
              {unread > 0 && <Count value={unread} tone="accent" />}
            </Link>
          )
        })}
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
