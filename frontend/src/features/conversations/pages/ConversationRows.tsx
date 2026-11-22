import { useQueryClient } from '@tanstack/react-query'
import { Hash, Lock, PenLine } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { Avatar } from '@/components/ui/Avatar'
import { Count } from '@/components/ui/Badge'
import { iconSm } from '@/components/ui/icon'
import { formatRelative } from '@/lib/format'
import { cn } from '@/lib/cn'
import type { Conversation } from '../api'
import { draftKey, useDrafts } from '../composer/drafts'
import { useConversationHref, useHomeWorkspaces, workspaceMark } from '../home'
import { conversationTitle, othersOf } from '../names'
import type { PeopleDirectory } from '../people'
import { PresenceDot } from '../presence/PresenceDot'
import { PersonName } from '@/features/account/status/PersonStatus'
import { unreadOf } from '../sidebar/ConversationsSection'
import { prefetchTimeline } from '../view/useTimeline'

/** Conversations as a list of their own: the home on a phone, the unread view. */
export function ConversationRows({
  conversations,
  people,
  projectName,
}: {
  conversations: Conversation[]
  people: PeopleDirectory
  projectName: (id: string | null) => string | undefined
}) {
  const { t, i18n } = useTranslation('conversations')
  const queryClient = useQueryClient()
  const drafts = useDrafts()
  const hrefOf = useConversationHref()
  const homeOf = useHomeWorkspaces()
  return (
    <ul className="divide-y divide-border border-y border-border">
      {conversations.map((conversation) => {
        const title = conversationTitle(conversation, people, t)
        const { unread, count } = unreadOf(conversation)
        const others = othersOf(conversation, people.me)
        const muted = conversation.membership?.muted
        // Presence and status are known for the people of this workspace only.
        const home = homeOf(conversation)
        const peer = others.length === 1 && !home ? others[0] : undefined
        return (
          <li key={conversation.id}>
            <Link
              to={hrefOf(conversation)}
              onPointerEnter={() => prefetchTimeline(queryClient, conversation.id)}
              className={cn(
                'flex min-h-14 items-center gap-3 px-1 py-2.5 transition-colors duration-(--duration-fast) hover:bg-subtle',
                muted && 'opacity-60',
              )}
            >
              <span className="relative grid size-8 shrink-0 place-items-center rounded-md bg-muted text-fg-muted">
                {conversation.kind !== 'channel' ? (
                  <>
                    <Avatar
                      name={title}
                      userId={others.length === 1 ? others[0] : undefined}
                      size="lg"
                      decorative
                    />
                    {peer ? (
                      <PresenceDot
                        presence={people.presence(peer)}
                        paused={Boolean(people.paused(peer))}
                        className="absolute -right-0.5 -bottom-0.5"
                      />
                    ) : null}
                  </>
                ) : conversation.is_private ? (
                  <Lock aria-hidden className={iconSm} />
                ) : (
                  <Hash aria-hidden className={iconSm} />
                )}
              </span>
              <span className="min-w-0 flex-1 leading-snug">
                {conversation.kind === 'channel' ? (
                  <span className={cn('block truncate', unread ? 'font-semibold' : 'font-medium')}>
                    #{title}
                  </span>
                ) : (
                  <PersonName
                    name={title}
                    status={peer ? people.status(peer) : null}
                    className={cn('flex', unread ? 'font-semibold' : 'font-medium')}
                  />
                )}
                <span className="flex min-w-0 items-center gap-1 text-xs text-fg-subtle">
                  {home ? (
                    <Avatar
                      name={home.name}
                      icon={home.icon}
                      size="xs"
                      shape="square"
                      decorative
                      className={workspaceMark}
                    />
                  ) : null}
                  <span className="min-w-0 truncate">
                    {[
                      home ? home.name : null,
                      conversation.kind === 'channel' && !home
                        ? projectName(conversation.project_id)
                        : null,
                      conversation.last_message_at
                        ? formatRelative(conversation.last_message_at, i18n.language)
                        : null,
                    ]
                      .filter(Boolean)
                      .join(' · ')}
                  </span>
                </span>
              </span>
              {drafts.has(draftKey(people.me, conversation.id)) ? (
                <PenLine aria-label={t('sidebar.draft')} className={cn(iconSm, 'text-fg-subtle')} />
              ) : null}
              {count > 0 && !muted ? (
                <Count
                  value={count}
                  tone="accent"
                  aria-label={t('sidebar.unreadCount', { count })}
                />
              ) : unread && !muted ? (
                <span aria-label={t('sidebar.unread')} className="size-2 rounded-full bg-accent" />
              ) : null}
            </Link>
          </li>
        )
      })}
    </ul>
  )
}
