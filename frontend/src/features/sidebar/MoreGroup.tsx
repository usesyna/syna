import {
  ChevronDown,
  ChevronRight,
  Eye,
  Folder,
  Hash,
  Lock,
  MessagesSquare,
  Plug,
  RotateCcw,
  Star,
  Wrench,
} from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { useWorkspaces } from '@/api/hooks'
import { Avatar } from '@/components/ui/Avatar'
import { Count } from '@/components/ui/Badge'
import { iconSm } from '@/components/ui/icon'
import { Tooltip } from '@/components/ui/Tooltip'
import { ConfirmDialog } from '@/components/ConfirmDialog'
import type { Conversation } from '@/features/conversations/api'
import { conversationTitle, peerOf } from '@/features/conversations/names'
import { usePeopleDirectory } from '@/features/conversations/people'
import { waitingIn } from '@/features/conversations/sidebar/groups'
import {
  CONVERSATION_VIEW_ICONS,
  useScheduledCount,
} from '@/features/conversations/sidebar/ConversationViews'
import { useCurrentWorkspace } from '@/features/shell/WorkspaceContext'
import { cn } from '@/lib/cn'
import { paths } from '@/lib/paths'
import { useSidebarArrangement } from './context'
import type { SidebarArrangementValue } from './context'
import type { ConversationViewKey, HideableKind, SectionKey } from './layout'

const SECTION_ICONS: Record<SectionKey, ReactNode> = {
  tools: <Wrench aria-hidden />,
  favourites: <Star aria-hidden />,
  projects: <Folder aria-hidden />,
  conversations: <MessagesSquare aria-hidden />,
  sources: <Plug aria-hidden />,
}

/** What waits behind what is hidden: counts that must not be missed. */
export function waitingCounts(value: SidebarArrangementValue) {
  const { arrangement, tools, conversations } = value
  const hiddenSections = new Set(arrangement.sections.hidden)
  const tool = (id: string) => tools.get(id)?.count ?? 0
  const conversation = (id: string) => {
    const found = conversations.get(id)
    return found ? waitingIn(found) : 0
  }
  const section: Record<SectionKey, number> = {
    tools: hiddenSections.has('tools')
      ? arrangement.tools.visible.reduce((sum, id) => sum + tool(id), 0)
      : 0,
    conversations: hiddenSections.has('conversations')
      ? Object.values(arrangement.conversations)
          .flatMap((group) => group.visible)
          .reduce((sum, id) => sum + conversation(id), 0)
      : 0,
    favourites: 0,
    projects: 0,
    sources: 0,
  }
  const hiddenConversations = Object.values(arrangement.conversations).flatMap(
    (group) => group.hidden,
  )
  const total =
    Object.values(section).reduce((sum, count) => sum + count, 0) +
    arrangement.tools.hidden.reduce((sum, id) => sum + tool(id), 0) +
    hiddenConversations.reduce((sum, id) => sum + conversation(id), 0)
  return { section, tool, conversation, hiddenConversations, total }
}

/**
 * The quiet group at the bottom of the sidebar: what the person hid, each with a
 * way back, and the reset. Counts of what is hidden still show here.
 */
export function MoreGroup({ workspaceSlug }: { workspaceSlug: string }) {
  const { t } = useTranslation('sidebar')
  const workspaces = useWorkspaces()
  const value = useSidebarArrangement()
  const [open, setOpen] = useState(false)
  const [confirming, setConfirming] = useState(false)
  const box = useRef<HTMLDivElement>(null)
  // Opened at the bottom of a long list, what it holds comes into view.
  useEffect(() => {
    if (open) box.current?.scrollIntoView({ block: 'nearest' })
  }, [open])
  if (!value?.customisable) return null
  const { arrangement, tools, projects } = value
  const waiting = waitingCounts(value)
  const hidden =
    arrangement.sections.hidden.length +
    arrangement.tools.hidden.length +
    arrangement.projects.hidden.length +
    arrangement.conversationViews.hidden.length +
    waiting.hiddenConversations.length
  if (!hidden && !value.customised) return null

  const branch = 'sidebar-more'
  const Chevron = open ? ChevronDown : ChevronRight
  const showAgain = (kind: HideableKind, key: string, name: string) => value.show(kind, key, name)

  return (
    <div ref={box} className="mt-4 scroll-mb-2">
      <button
        type="button"
        aria-expanded={open}
        aria-controls={branch}
        onClick={() => setOpen(!open)}
        className={cn(
          'flex h-(--row-height) w-full cursor-pointer items-center gap-2 rounded-sm px-2 text-left text-xs font-semibold text-fg-subtle',
          'transition-colors duration-(--duration-fast) ease-out hover:bg-glass-hover hover:text-fg-muted',
          'focus-visible:shadow-focus focus-visible:outline-none',
        )}
      >
        <Chevron aria-hidden className="-mr-0.75 -ml-0.5 size-3.5" />
        <span>{t('more.title')}</span>
        {hidden ? (
          <span className="font-medium text-fg-subtle/80">
            {t('more.count', { count: hidden })}
          </span>
        ) : null}
        {waiting.total > 0 && !open ? (
          <span className="ml-auto inline-flex items-center pr-1">
            <i aria-hidden className="size-1.5 rounded-full bg-accent" />
            <span className="sr-only">{t('more.waiting')}</span>
          </span>
        ) : null}
      </button>
      {open ? (
        <div id={branch} className="grid gap-px pt-0.5">
          {arrangement.sections.hidden.length ? (
            <Group title={t('more.sections')}>
              {arrangement.sections.hidden.map((key) => {
                const name = t(`sections.${key}`)
                return (
                  <HiddenRow
                    key={key}
                    icon={SECTION_ICONS[key]}
                    name={name}
                    count={waiting.section[key]}
                    onShow={() => showAgain('section', key, name)}
                  />
                )
              })}
            </Group>
          ) : null}
          {arrangement.tools.hidden.length ? (
            <Group title={t('more.tools')}>
              {arrangement.tools.hidden.map((key) => {
                const entry = tools.get(key)
                if (!entry) return null
                return (
                  <HiddenRow
                    key={key}
                    icon={entry.icon}
                    name={entry.label}
                    href={entry.href}
                    count={entry.count}
                    countLabel={entry.countLabel}
                    onShow={() => showAgain('tool', key, entry.label)}
                  />
                )
              })}
            </Group>
          ) : null}
          {arrangement.projects.hidden.length ? (
            <Group title={t('more.projects')}>
              {arrangement.projects.hidden.map((key) => {
                const project = projects.get(key)
                const home = workspaces.find((w) => w.id === project?.workspace_id)
                if (!project || !home) return null
                return (
                  <HiddenRow
                    key={key}
                    icon={
                      <Avatar
                        name={project.name}
                        icon={project.icon}
                        size="xs"
                        shape="square"
                        decorative
                      />
                    }
                    name={project.name}
                    href={paths.project(home.slug, project.slug)}
                    onShow={() => showAgain('project', key, project.name)}
                  />
                )
              })}
            </Group>
          ) : null}
          {waiting.hiddenConversations.length || arrangement.conversationViews.hidden.length ? (
            <Group title={t('more.conversations')}>
              {arrangement.conversationViews.hidden.length ? (
                <HiddenConversationViews
                  views={arrangement.conversationViews.hidden as ConversationViewKey[]}
                  value={value}
                  workspaceSlug={workspaceSlug}
                />
              ) : null}
              <HiddenConversations
                ids={waiting.hiddenConversations}
                value={value}
                workspaceSlug={workspaceSlug}
              />
            </Group>
          ) : null}
          {!hidden ? (
            <p className="px-2 py-1 text-xs text-fg-subtle">{t('more.nothingHidden')}</p>
          ) : null}
          <button
            type="button"
            onClick={() => setConfirming(true)}
            className={cn(
              'mt-1 flex h-(--row-height) w-full cursor-pointer items-center gap-2 rounded-sm px-2 text-left text-xs font-medium text-fg-subtle',
              'transition-colors duration-(--duration-fast) ease-out hover:bg-glass-hover hover:text-fg',
              'focus-visible:shadow-focus focus-visible:outline-none [&>svg]:size-3.5',
            )}
          >
            <RotateCcw aria-hidden />
            {t('more.reset')}
          </button>
        </div>
      ) : null}
      <ConfirmDialog
        open={confirming}
        onOpenChange={setConfirming}
        title={t('more.resetTitle')}
        confirmLabel={t('more.resetConfirm')}
        onConfirm={() => {
          setConfirming(false)
          value.reset()
        }}
      >
        <p>{t('more.resetBody')}</p>
      </ConfirmDialog>
    </div>
  )
}

function Group({ title, children }: { title: string; children: ReactNode }) {
  return (
    <div role="group" aria-label={title} className="grid gap-px">
      <p
        aria-hidden
        className="px-2 pt-1.5 pb-0.5 text-2xs font-semibold tracking-wide text-fg-subtle/80 uppercase"
      >
        {title}
      </p>
      {children}
    </div>
  )
}

function HiddenRow({
  icon,
  name,
  href,
  count,
  countLabel,
  countTone = 'accent',
  onShow,
}: {
  icon: ReactNode
  name: string
  href?: string
  count?: number
  countLabel?: string
  /** Accent for what waits to be read; neutral for a plain tally (scheduled messages). */
  countTone?: 'accent' | 'neutral'
  onShow: () => void
}) {
  const { t } = useTranslation('sidebar')
  const label = (
    <>
      <span className="grid w-4 shrink-0 place-items-center text-fg-subtle [&>svg]:size-4">
        {icon}
      </span>
      <span className="min-w-0 flex-1 truncate">{name}</span>
      {count ? (
        <Count value={count} tone={countTone} aria-label={countLabel ?? String(count)} />
      ) : null}
    </>
  )
  const body =
    'flex min-w-0 flex-1 items-center gap-2 self-stretch rounded-sm px-2 outline-offset-[-2px]'
  return (
    <div className="group/row flex h-(--row-height) min-w-0 items-center gap-1 rounded-sm text-sm font-medium text-fg-muted transition-colors duration-(--duration-fast) ease-out hover:bg-glass-hover hover:text-fg">
      {href ? (
        <Link to={href} className={body}>
          {label}
        </Link>
      ) : (
        <span className={body}>{label}</span>
      )}
      {/* An icon, so that the name keeps the room in every language. */}
      <Tooltip content={t('more.showAgain')}>
        <button
          type="button"
          aria-label={t('more.showAgainName', { name })}
          onClick={onShow}
          className={cn(
            'mr-1 grid size-6 shrink-0 cursor-pointer place-items-center rounded-xs text-secondary-text',
            'transition-colors duration-(--duration-fast) ease-out hover:bg-glass-active',
            'focus-visible:shadow-focus focus-visible:outline-none',
          )}
        >
          <Eye aria-hidden className="size-3.5" />
        </button>
      </Tooltip>
    </div>
  )
}

function HiddenConversations({
  ids,
  value,
  workspaceSlug,
}: {
  ids: string[]
  value: SidebarArrangementValue
  workspaceSlug: string
}) {
  const { t } = useTranslation('conversations')
  const people = usePeopleDirectory()
  const workspaces = useWorkspaces()
  // A conversation of another workspace opens there.
  const homeSlug = (conversation: Conversation) =>
    workspaces.find((entry) => entry.id === conversation.workspace_id)?.slug
  return ids.map((id) => {
    const conversation: Conversation | undefined = value.conversations.get(id)
    if (!conversation) return null
    const channel = conversation.kind === 'channel'
    const name = channel ? (conversation.name ?? '') : conversationTitle(conversation, people, t)
    const count = waitingIn(conversation)
    return (
      <HiddenRow
        key={id}
        icon={
          channel ? (
            conversation.is_private ? (
              <Lock aria-hidden className={iconSm} />
            ) : (
              <Hash aria-hidden className={iconSm} />
            )
          ) : (
            <Avatar name={name} userId={peerOf(conversation, people.me)} size="xs" decorative />
          )
        }
        name={name}
        href={paths.conversation(homeSlug(conversation) ?? workspaceSlug, id)}
        count={count}
        countLabel={count ? t('sidebar.unreadCount', { count }) : undefined}
        onShow={() => value.show('conversation', id, name)}
      />
    )
  })
}

/** Threads, Saved and Scheduled when hidden: still a click away, Scheduled with its count. */
function HiddenConversationViews({
  views,
  value,
  workspaceSlug,
}: {
  views: ConversationViewKey[]
  value: SidebarArrangementValue
  workspaceSlug: string
}) {
  const { t } = useTranslation('conversations')
  const scheduled = useScheduledCount(useCurrentWorkspace().id)
  return views.map((view) => {
    const name = t(`${view}.title`)
    return (
      <HiddenRow
        key={view}
        icon={CONVERSATION_VIEW_ICONS[view]}
        name={name}
        href={paths.conversations(workspaceSlug, view)}
        count={view === 'scheduled' ? scheduled : undefined}
        countTone="neutral"
        onShow={() => value.show('conversationView', view, name)}
      />
    )
  })
}
