import { useQueryClient } from '@tanstack/react-query'
import {
  Bookmark,
  CalendarClock,
  ChevronDown,
  ChevronRight,
  Compass,
  Hash,
  Lock,
  MessageSquarePlus,
  MessagesSquare,
  PenLine,
  Plus,
  Smile,
  SquarePen,
} from 'lucide-react'
import { Fragment, useMemo, useState } from 'react'
import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useLocation } from 'react-router'
import type { Level, Project, Workspace } from '@/api/hooks'
import { useLevels, useProjects } from '@/api/hooks'
import { LevelTag } from '@/components/LevelTag'
import { Avatar } from '@/components/ui/Avatar'
import { Count } from '@/components/ui/Badge'
import { IconButton } from '@/components/ui/Button'
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from '@/components/ui/DropdownMenu'
import { iconSm } from '@/components/ui/icon'
import { Skeleton } from '@/components/ui/Skeleton'
import { Tooltip } from '@/components/ui/Tooltip'
import { rowClasses } from '@/features/shell/Sidebar'
import { cn } from '@/lib/cn'
import { paths } from '@/lib/paths'
import { useConversations, useMyStatus } from '../api'
import type { Conversation } from '../api'
import { draftKey, useDrafts } from '../composer/drafts'
import { isGuest } from '@/features/guests/access'
import { openCount, useScheduled } from '../scheduled/api'
import { useConversationDialogs } from '../manage/dialogs'
import { conversationTitle, othersOf } from '../names'
import { usePeopleDirectory } from '../people'
import { PresenceDot } from '../presence/PresenceDot'
import { useCollapsedSections } from '../recent'
import { prefetchTimeline } from '../view/useTimeline'

const ghostOnCanvas = 'hover:not-disabled:bg-glass-hover active:not-disabled:bg-glass-active'

/** What is waiting in a conversation for the person. */
export function unreadOf(conversation: Conversation) {
  const membership = conversation.membership
  if (!membership || conversation.archived_at) return { unread: false, count: 0 }
  const direct = conversation.kind !== 'channel'
  return {
    unread: membership.unread_count > 0,
    // Direct messages count every message; channels only what mentions the person.
    count: direct ? membership.unread_count : membership.mention_count,
  }
}

/** The conversations of the workspace in the sidebar: channels by project, then direct ones. */
export function ConversationsSection({ workspace }: { workspace: Workspace }) {
  const { t } = useTranslation('conversations')
  const { pathname } = useLocation()
  const people = usePeopleDirectory()
  const conversations = useConversations(workspace.id)
  const projects = useProjects(workspace.id).data
  const levels = useLevels(workspace.id).data
  const sections = useCollapsedSections(people.me)
  const drafts = useDrafts()
  const dialogs = useConversationDialogs()
  const queryClient = useQueryClient()
  const ws = workspace.slug
  const tGuests = useTranslation('guests').t
  const guest = isGuest(workspace)
  const canCreate = workspace.role !== 'viewer' && !guest
  const status = useMyStatus().data

  const groups = useMemo(() => {
    const live = (conversations.data ?? []).filter((item) => !item.archived_at)
    const channels = live.filter((item) => item.kind === 'channel')
    const byProject = new Map<string, Conversation[]>()
    for (const channel of channels) {
      const list = byProject.get(channel.project_id!) ?? []
      list.push(channel)
      byProject.set(channel.project_id!, list)
    }
    const ordered = (projects ?? [])
      .filter((project) => byProject.has(project.id))
      .map((project) => ({
        project,
        channels: byProject
          .get(project.id)!
          .sort((a, b) => (a.name ?? '').localeCompare(b.name ?? '')),
      }))
    // Channels of projects the person cannot list (a guest knows only the channels they were added to).
    const placed = new Set(ordered.flatMap((group) => group.channels.map((channel) => channel.id)))
    const loose = channels
      .filter((channel) => !placed.has(channel.id))
      .sort((a, b) => (a.name ?? '').localeCompare(b.name ?? ''))
    const direct = live
      .filter((item) => item.kind !== 'channel')
      .sort((a, b) =>
        (b.last_message_at ?? b.created_at).localeCompare(a.last_message_at ?? a.created_at),
      )
    return { ordered, loose, direct }
  }, [conversations.data, projects])

  const currentId = /\/c\/([0-9a-f-]{36})/.exec(pathname)?.[1]
  const prefetch = (id: string) => prefetchTimeline(queryClient, id)

  const row = (
    conversation: Conversation,
    icon: ReactNode,
    label: string,
    trailing?: ReactNode,
  ) => {
    const { unread, count } = unreadOf(conversation)
    const muted = conversation.membership?.muted
    const hasDraft = drafts.has(draftKey(conversation.id))
    const current = conversation.id === currentId
    return (
      <Link
        key={conversation.id}
        to={paths.conversation(ws, conversation.id)}
        aria-current={current ? 'page' : undefined}
        onPointerEnter={() => prefetch(conversation.id)}
        onFocus={() => prefetch(conversation.id)}
        aria-label={[
          label,
          count ? t('sidebar.unreadCount', { count }) : unread ? t('sidebar.unread') : '',
          hasDraft ? t('sidebar.draft') : '',
          muted ? t('sidebar.muted') : '',
        ]
          .filter(Boolean)
          .join(', ')}
        className={cn(
          rowClasses,
          'pl-6.5',
          unread && !muted && 'font-semibold text-fg [&>svg]:text-fg',
          muted && !current && 'opacity-60',
        )}
      >
        {icon}
        <span className="min-w-0 flex-1 truncate">{label}</span>
        {trailing}
        {hasDraft && !current ? (
          <Tooltip content={t('sidebar.draft')}>
            <PenLine aria-hidden className={cn(iconSm, 'text-fg-subtle')} />
          </Tooltip>
        ) : null}
        {count > 0 && !muted ? <Count value={count} tone="accent" aria-hidden /> : null}
      </Link>
    )
  }

  const projectTag = (channel: Conversation, project: Project) => {
    if (channel.level_rank === project.default_level_rank) return null
    const level = levels?.find((item: Level) => item.rank === channel.level_rank)
    return level ? <LevelTag level={level} plain className="shrink-0 text-2xs" /> : null
  }

  const viewHref = (view: 'threads' | 'saved' | 'scheduled') => paths.conversations(ws, view)
  const scheduledCount = openCount(useScheduled(workspace.id).data)

  return (
    <>
      <div className="mt-4 flex h-6.5 items-center justify-between pr-1 pl-2 text-xs font-semibold text-fg-subtle">
        <h2>
          <Link to={paths.conversations(ws)} className="hover:text-fg">
            {t('nav.title')}
          </Link>
        </h2>
        <DropdownMenu>
          <DropdownMenuTrigger asChild>
            <IconButton
              size="xs"
              label={t('sidebar.new')}
              icon={<Plus aria-hidden className={iconSm} />}
              className={ghostOnCanvas}
            />
          </DropdownMenuTrigger>
          <DropdownMenuContent align="start" className="w-56">
            {canCreate ? (
              <DropdownMenuItem
                icon={<Hash aria-hidden />}
                onSelect={() => dialogs.open('channel')}
              >
                {t('sidebar.newChannel')}
              </DropdownMenuItem>
            ) : null}
            <DropdownMenuItem
              icon={<MessageSquarePlus aria-hidden />}
              onSelect={() => dialogs.open('direct')}
            >
              {t('sidebar.newMessage')}
            </DropdownMenuItem>
            {guest ? null : (
              <DropdownMenuItem
                icon={<Compass aria-hidden />}
                onSelect={() => dialogs.open('browse')}
              >
                {t('sidebar.browse')}
              </DropdownMenuItem>
            )}
          </DropdownMenuContent>
        </DropdownMenu>
      </div>
      <nav aria-label={t('nav.title')} className="grid gap-px">
        <button
          type="button"
          onClick={() => dialogs.open('status')}
          className={cn(rowClasses, 'w-full cursor-pointer text-left')}
        >
          {status?.emoji ? (
            <span aria-hidden className="grid w-4 place-items-center text-sm">
              {status.emoji}
            </span>
          ) : (
            <Smile aria-hidden />
          )}
          <span className={cn('min-w-0 flex-1 truncate', !status && 'text-fg-subtle')}>
            {status?.text || t('status.title')}
          </span>
        </button>
        <Link
          to={viewHref('threads')}
          aria-current={pathname === viewHref('threads') ? 'page' : undefined}
          className={rowClasses}
        >
          <MessagesSquare aria-hidden />
          <span className="min-w-0 flex-1 truncate">{t('threads.title')}</span>
        </Link>
        <Link
          to={viewHref('saved')}
          aria-current={pathname === viewHref('saved') ? 'page' : undefined}
          className={rowClasses}
        >
          <Bookmark aria-hidden />
          <span className="min-w-0 flex-1 truncate">{t('saved.title')}</span>
        </Link>
        {scheduledCount > 0 || pathname === viewHref('scheduled') ? (
          <Link
            to={viewHref('scheduled')}
            aria-current={pathname === viewHref('scheduled') ? 'page' : undefined}
            className={rowClasses}
          >
            <CalendarClock aria-hidden />
            <span className="min-w-0 flex-1 truncate">{t('scheduled.title')}</span>
            {scheduledCount > 0 ? <Count value={scheduledCount} /> : null}
          </Link>
        ) : null}
        {conversations.isPending ? (
          <div aria-busy className="grid gap-3 px-2 py-2">
            <span className="sr-only">{t('sidebar.loading')}</span>
            <Skeleton className="w-3/4" />
            <Skeleton className="w-1/2" />
          </div>
        ) : null}
        {groups.ordered.map(({ project, channels }) => (
          <Group
            key={project.id}
            id={`project-${project.id}`}
            label={project.name}
            collapsed={sections.isCollapsed(project.id)}
            onToggle={() => sections.toggle(project.id)}
            unread={channels.some(
              (channel) => unreadOf(channel).unread && !channel.membership?.muted,
            )}
          >
            {channels.map((channel) =>
              row(
                channel,
                channel.is_private ? (
                  <Lock aria-hidden className={iconSm} />
                ) : (
                  <Hash aria-hidden className={iconSm} />
                ),
                channel.name ?? '',
                projectTag(channel, project),
              ),
            )}
          </Group>
        ))}
        {groups.loose.length ? (
          <Group
            id="loose"
            label={tGuests('channelsGroup')}
            collapsed={sections.isCollapsed('loose')}
            onToggle={() => sections.toggle('loose')}
            unread={groups.loose.some((item) => unreadOf(item).unread && !item.membership?.muted)}
          >
            {groups.loose.map((channel) =>
              row(
                channel,
                channel.is_private ? (
                  <Lock aria-hidden className={iconSm} />
                ) : (
                  <Hash aria-hidden className={iconSm} />
                ),
                channel.name ?? '',
              ),
            )}
          </Group>
        ) : null}
        {groups.direct.length ? (
          <Group
            id="direct"
            label={t('sidebar.direct')}
            collapsed={sections.isCollapsed('direct')}
            onToggle={() => sections.toggle('direct')}
            unread={groups.direct.some((item) => unreadOf(item).unread && !item.membership?.muted)}
          >
            {groups.direct.map((conversation) => {
              const others = othersOf(conversation, people.me)
              const title = conversationTitle(conversation, people, t)
              const icon =
                others.length === 1 ? (
                  <span className="relative inline-flex">
                    <Avatar name={title} size="xs" decorative />
                    <PresenceDot
                      presence={people.presence(others[0]!)}
                      className="absolute -right-0.5 -bottom-0.5 size-1.75"
                    />
                  </span>
                ) : others.length === 0 ? (
                  <SquarePen aria-hidden className={iconSm} />
                ) : (
                  <span className="grid size-4.5 place-items-center rounded-full bg-muted text-2xs font-bold text-fg-muted">
                    {others.length + 1}
                  </span>
                )
              const status = others.length === 1 ? people.status(others[0]!) : null
              return row(
                conversation,
                icon,
                title,
                status?.emoji ? (
                  <span aria-hidden className="text-xs">
                    {status.emoji}
                  </span>
                ) : undefined,
              )
            })}
          </Group>
        ) : null}
        {!conversations.isPending &&
        !groups.ordered.length &&
        !groups.loose.length &&
        !groups.direct.length &&
        guest ? (
          <p className="px-2 py-2 text-sm text-fg-subtle">{tGuests('waiting.body')}</p>
        ) : null}
        {!conversations.isPending &&
        !groups.ordered.length &&
        !groups.loose.length &&
        !groups.direct.length &&
        !guest ? (
          <button
            type="button"
            onClick={() => dialogs.open(canCreate ? 'channel' : 'browse')}
            className={cn(rowClasses, 'w-full cursor-pointer text-left')}
          >
            <Plus aria-hidden />
            <span className="min-w-0 flex-1 truncate">
              {canCreate ? t('sidebar.firstChannel') : t('sidebar.browse')}
            </span>
          </button>
        ) : null}
      </nav>
    </>
  )
}

function Group({
  id,
  label,
  collapsed,
  onToggle,
  unread,
  children,
}: {
  id: string
  label: string
  collapsed: boolean
  onToggle: () => void
  unread: boolean
  children: ReactNode
}) {
  const Chevron = collapsed ? ChevronRight : ChevronDown
  const [branch] = useState(() => `conversations-${id}`)
  return (
    <Fragment>
      <button
        type="button"
        aria-expanded={!collapsed}
        aria-controls={branch}
        onClick={onToggle}
        className={cn(
          rowClasses,
          'mt-1 w-full cursor-pointer text-left text-xs text-fg-subtle',
          unread && collapsed && 'font-semibold text-fg',
        )}
      >
        <Chevron aria-hidden className="-mr-0.75 -ml-0.5 size-3.5" />
        <span className="min-w-0 flex-1 truncate">{label}</span>
      </button>
      {collapsed ? null : (
        <div id={branch} className="grid gap-px">
          {children}
        </div>
      )}
    </Fragment>
  )
}
