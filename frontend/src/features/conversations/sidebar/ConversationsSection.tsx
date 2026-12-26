import { useQueryClient } from '@tanstack/react-query'
import {
  ChevronDown,
  ChevronRight,
  Compass,
  FolderPlus,
  Hash,
  Lock,
  MessageSquarePlus,
  PenLine,
  Plus,
  SquarePen,
} from 'lucide-react'
import { useMemo, useState } from 'react'
import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { OpenBesideItem } from '@/features/beside/OpenBesideItem'
import { Link, useLocation } from 'react-router'
import type { Level, Project, Workspace } from '@/api/hooks'
import { useLevels, useProjects, useWorkspaces } from '@/api/hooks'
import { defaultLevelKey, levelName } from '@/components/LevelTag'
import { Avatar } from '@/components/ui/Avatar'
import { Count } from '@/components/ui/Badge'
import { IconButton } from '@/components/ui/Button'
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
  useOpenAfterMenu,
} from '@/components/ui/DropdownMenu'
import { iconSm } from '@/components/ui/icon'
import { Skeleton } from '@/components/ui/Skeleton'
import { Tooltip } from '@/components/ui/Tooltip'
import { rowClasses } from '@/features/shell/Sidebar'
import { cn } from '@/lib/cn'
import { paths } from '@/lib/paths'
import {
  ArrangeMenu,
  roomForActions,
  useRowMenu,
  yieldsToActions,
} from '@/features/sidebar/ArrangeMenu'
import { useSidebarArrangement } from '@/features/sidebar/context'
import { FavouriteMenuItem } from '@/features/sidebar/FavouriteControls'
import { useArrangeSlot } from '@/features/sidebar/slot'
import { useSortable } from '@/features/sidebar/sortable'
import { useSectionCollapsed } from '@/features/sidebar/collapsed'
import { SectionToggle } from '@/features/sidebar/SectionToggle'
import { AllMessagesLink } from '@/features/sidebar/SidebarMessages'
import { useBrowseChannels } from '../api'
import type { Conversation } from '../api'
import { draftKey, useDrafts } from '../composer/drafts'
import { HomeWorkspaceTag, homeWorkspaceOf } from '../home'
import { useGlobalConversations } from '../global/api'
import { isGuest } from '@/features/guests/access'
import { useConversationDialogs } from '../manage/dialogs'
import { conversationTitle, othersOf } from '../names'
import { usePeopleDirectory } from '../people'
import { PresenceDot } from '../presence/PresenceDot'
import { StatusEmoji } from '@/features/account/status/PersonStatus'
import { useCollapsedSections } from '../recent'
import { prefetchTimeline } from '../view/useTimeline'
import { ConversationViews } from './ConversationViews'
import { LOOSE_GROUP, conversationGroups, unreadOf } from './groups'
import type { ConversationGroup } from './groups'
import { MoveToSection, SectionDialog, SectionItems } from './sections'
import type { SectionDraft } from './sections'
import type { useSidebarConversations } from './useSidebarConversations'

const ghostOnCanvas = 'hover:not-disabled:bg-glass-hover active:not-disabled:bg-glass-active'

export { unreadOf }

/** The conversations of the workspace in the sidebar: channels by project, then direct ones. */
export function ConversationsSection({
  workspace,
  conversations,
}: {
  workspace: Workspace
  conversations: ReturnType<typeof useSidebarConversations>
}) {
  const { t } = useTranslation('conversations')
  const { t: tSidebar } = useTranslation('sidebar')
  const { pathname } = useLocation()
  const people = usePeopleDirectory()
  const projects = useProjects(workspace.id).data
  const levels = useLevels(workspace.id).data
  const sections = useCollapsedSections(people.me)
  const drafts = useDrafts()
  const dialogs = useConversationDialogs()
  const queryClient = useQueryClient()
  const ws = workspace.slug
  const workspaces = useWorkspaces()
  // Conversations of other workspaces open there, with their people and levels.
  const homeOf = (conversation: Conversation) =>
    homeWorkspaceOf(conversation, workspaces, workspace.id)
  const tGuests = useTranslation('guests').t
  const guest = isGuest(workspace)
  // A personal workspace only lists conversations of other workspaces: nothing starts here.
  const personal = workspace.kind === 'personal'
  const canCreate = workspace.role !== 'viewer' && !guest && !personal

  const arranging = useSidebarArrangement()
  const slot = useArrangeSlot()
  const groups = useMemo(() => {
    if (!arranging) return conversationGroups(conversations.data, projects)
    const { arrangement, groups: all } = arranging
    const byKey = new Map(all.map((group) => [group.key, group]))
    return arrangement.conversationGroups.order.flatMap((key) => {
      const group = byKey.get(key)
      const shown = arrangement.conversations[key]?.visible
      if (!group || !shown) return []
      const byId = new Map(group.conversations.map((item) => [item.id, item]))
      const visible = shown.flatMap((id) => byId.get(id) ?? [])
      // A group whose conversations are all hidden is left out with them; a section the person
      // made stays, to be filled or removed.
      return visible.length || group.section ? [{ ...group, conversations: visible }] : []
    })
  }, [conversations.data, projects, arranging])
  const total = (conversations.data ?? []).filter((item) => !item.archived_at).length
  const allHidden =
    Boolean(arranging) && total > 0 && groups.every((group) => !group.conversations.length)
  const [draft, setDraft] = useState<SectionDraft | null>(null)
  const newMenu = useOpenAfterMenu()
  const [collapsed, toggleCollapsed] = useSectionCollapsed(workspace.id, 'conversations')
  // Folded, the header still counts what waits, as the rows would have.
  const heard = (conversations.data ?? []).filter(
    (item) => unreadOf(item).unread && !item.membership?.muted,
  )
  const waiting = heard.reduce((sum, item) => sum + unreadOf(item).count, 0)
  // Someone in no conversation is offered the channels they can join before a new one.
  const lonely = !conversations.isPending && total === 0 && !guest && !personal
  const joinable = useBrowseChannels(workspace.id, lonely && canCreate)
  const offerFirst =
    canCreate && joinable.isSuccess && !joinable.data.some((item) => !item.archived_at)

  const currentId = /^\/messages\/([^/]+)/.exec(pathname)?.[1]
  const globalList = useGlobalConversations({ sidebar: true, workspace_id: workspace.id })
  const prefetch = (id: string) => prefetchTimeline(queryClient, id)

  const row = (
    conversation: Conversation,
    icon: ReactNode,
    label: string,
    group: ConversationGroup,
    trailing?: ReactNode,
    /** Right after the name, where hovering does not cover it (the level dot). */
    badge?: ReactNode,
  ) => {
    const { unread, count } = unreadOf(conversation)
    const muted = conversation.membership?.muted
    const hasDraft = drafts.has(draftKey(people.me, conversation.id))
    const current = conversation.id === currentId
    const home = homeOf(conversation)
    const mark = home ? <HomeWorkspaceTag workspace={home} /> : null
    return (
      <ArrangedRow
        key={conversation.id}
        group={group}
        id={conversation.id}
        name={label}
        onNewSection={() => setDraft({ conversation: conversation.id })}
      >
        {(handle, yields) => (
          <Link
            {...handle}
            to={paths.conversation(home?.slug ?? ws, conversation.id)}
            aria-current={current ? 'page' : undefined}
            onPointerEnter={() => prefetch(conversation.id)}
            onFocus={() => prefetch(conversation.id)}
            aria-label={[
              label,
              home ? t('elsewhere.in', { name: home.name }) : '',
              count ? t('sidebar.unreadCount', { count }) : unread ? t('sidebar.unread') : '',
              hasDraft ? t('sidebar.draft') : '',
              muted ? t('sidebar.muted') : '',
            ]
              .filter(Boolean)
              .join(', ')}
            className={cn(
              rowClasses,
              'pl-6.5',
              yields && roomForActions,
              unread && !muted && 'font-semibold text-fg [&>svg]:text-fg',
              muted && !current && 'opacity-60',
            )}
          >
            {icon}
            {badge || mark ? (
              <span className="flex min-w-0 flex-1 items-center gap-1">
                <span className="min-w-0 truncate">{label}</span>
                {badge}
                {mark}
              </span>
            ) : (
              <span className="min-w-0 flex-1 truncate">{label}</span>
            )}
            <span className={cn('inline-flex items-center gap-2', yields)}>
              {trailing}
              {hasDraft && !current ? (
                <Tooltip content={t('sidebar.draft')}>
                  <PenLine aria-hidden className={cn(iconSm, 'text-fg-subtle')} />
                </Tooltip>
              ) : null}
              {count > 0 && !muted ? <Count value={count} tone="accent" aria-hidden /> : null}
            </span>
          </Link>
        )}
      </ArrangedRow>
    )
  }

  const projectTag = (channel: Conversation, group: ConversationGroup) => {
    const project: Project | undefined =
      group.project ?? projects?.find((item) => item.id === channel.project_id)
    if (!project || channel.level_rank === project.default_level_rank) return null
    const level = levels?.find((item: Level) => item.rank === channel.level_rank)
    return level ? <LevelDot level={level} /> : null
  }

  const directRow = (conversation: Conversation, group: ConversationGroup) => {
    const others = othersOf(conversation, people.me)
    const title = conversationTitle(conversation, people, t)
    // Presence and status are known for the people of this workspace only.
    const here = !homeOf(conversation)
    const icon =
      others.length === 1 ? (
        <span className="relative inline-flex">
          <Avatar name={title} userId={others[0]} size="xs" decorative />
          {here ? (
            <PresenceDot
              presence={people.presence(others[0]!)}
              paused={Boolean(people.paused(others[0]!))}
              className="absolute -right-0.5 -bottom-0.5 size-1.75"
            />
          ) : null}
        </span>
      ) : others.length === 0 ? (
        <SquarePen aria-hidden className={iconSm} />
      ) : (
        <span className="grid size-4.5 place-items-center rounded-full bg-muted text-2xs font-bold text-fg-muted">
          {others.length + 1}
        </span>
      )
    const status = others.length === 1 && here ? people.status(others[0]!) : null
    return row(
      conversation,
      icon,
      title,
      group,
      status ? <StatusEmoji status={status} className="text-xs" /> : undefined,
    )
  }

  return (
    <>
      {draft ? <SectionDialog draft={draft} onClose={() => setDraft(null)} /> : null}
      <div
        {...slot?.rowProps}
        {...slot?.handle}
        className="group/row flex h-6.5 items-center justify-between gap-1 pr-1 pl-2 text-xs font-semibold text-fg-subtle"
      >
        {/* The whole title folds the section, like the others; browsing is in the "+" menu. */}
        <h2 className="flex min-w-0 flex-1">
          <SectionToggle
            collapsed={collapsed}
            onToggle={toggleCollapsed}
            controls="sidebar-section-conversations"
          >
            {t('nav.title')}
          </SectionToggle>
        </h2>
        {collapsed && waiting > 0 ? (
          <Count
            value={waiting}
            tone="accent"
            aria-label={t('sidebar.unreadCount', { count: waiting })}
          />
        ) : collapsed && heard.length > 0 ? (
          <span className="grid size-4 place-items-center">
            <span aria-hidden className="size-1.5 rounded-full bg-fg-muted" />
            <span className="sr-only">{t('sidebar.unread')}</span>
          </span>
        ) : null}
        {slot?.menu}
        {personal ? null : (
          <DropdownMenu>
            <DropdownMenuTrigger asChild>
              <IconButton
                size="xs"
                label={t('sidebar.new')}
                icon={<Plus aria-hidden className={iconSm} />}
                className={ghostOnCanvas}
              />
            </DropdownMenuTrigger>
            <DropdownMenuContent
              align="start"
              className="w-56"
              onCloseAutoFocus={newMenu.onCloseAutoFocus}
            >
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
              {arranging?.customisable && total > 0 ? (
                <DropdownMenuItem
                  icon={<FolderPlus aria-hidden />}
                  disabled={arranging.status !== 'ready'}
                  onSelect={() => newMenu.later(() => setDraft({}))}
                >
                  {t('sections.new')}
                </DropdownMenuItem>
              ) : null}
            </DropdownMenuContent>
          </DropdownMenu>
        )}
      </div>
      <nav
        id="sidebar-section-conversations"
        hidden={collapsed}
        aria-label={t('nav.title')}
        className="grid gap-px"
      >
        {/* Threads, saved and scheduled messages stay with the workspace of each conversation. */}
        {personal ? null : <ConversationViews workspace={workspace} />}
        <nav aria-label={tSidebar('messages')} className="grid gap-px">
          <AllMessagesLink unread={globalList.data?.pages[0]?.unread_total ?? 0} />
          {conversations.isPending ? (
            <div aria-busy className="grid gap-3 px-2 py-2">
              <span className="sr-only">{t('sidebar.loading')}</span>
              <Skeleton className="w-3/4" />
              <Skeleton className="w-1/2" />
            </div>
          ) : null}
          {groups.map((group) => {
            const loose = group.key === LOOSE_GROUP
            const collapseKey = group.project?.id ?? group.key
            return (
              <Group
                key={group.key}
                groupKey={group.key}
                id={group.project ? `project-${group.project.id}` : group.key}
                section={group.section}
                onRename={() => group.section && setDraft({ section: group.section })}
                label={
                  group.section?.name ??
                  group.project?.name ??
                  (loose ? tGuests('channelsGroup') : t('sidebar.direct'))
                }
                collapsed={sections.isCollapsed(collapseKey)}
                onToggle={() => sections.toggle(collapseKey)}
                unread={group.conversations.some(
                  (item) => unreadOf(item).unread && !item.membership?.muted,
                )}
              >
                {distinctThreads(group.conversations).map((conversation) =>
                  conversation.kind === 'channel'
                    ? row(
                        conversation,
                        conversation.is_private ? (
                          <Lock aria-hidden className={iconSm} />
                        ) : (
                          <Hash aria-hidden className={iconSm} />
                        ),
                        conversation.name ?? '',
                        group,
                        undefined,
                        projectTag(conversation, group),
                      )
                    : directRow(conversation, group),
                )}
              </Group>
            )
          })}
          {allHidden ? (
            <p className="py-1 pr-2 pl-6.5 text-xs text-fg-subtle">{tSidebar('allHidden')}</p>
          ) : null}
          {!conversations.isPending && total === 0 && guest ? (
            <p className="px-2 py-2 text-sm text-fg-subtle">{tGuests('waiting.body')}</p>
          ) : null}
          {lonely && !(canCreate && joinable.isPending) ? (
            <button
              type="button"
              onClick={() => dialogs.open(offerFirst ? 'channel' : 'browse')}
              className={cn(rowClasses, 'w-full cursor-pointer text-left')}
            >
              <Plus aria-hidden />
              <span className="min-w-0 flex-1 truncate">
                {offerFirst ? t('sidebar.firstChannel') : t('sidebar.browse')}
              </span>
            </button>
          ) : null}
        </nav>
      </nav>
    </>
  )
}

function distinctThreads(conversations: Conversation[]) {
  const seen = new Set<string>()
  return conversations.filter((conversation) => {
    if (conversation.kind === 'channel' || !conversation.participant_ids?.length) return true
    const key = [...conversation.participant_ids].sort().join(',')
    if (seen.has(key)) return false
    seen.add(key)
    return true
  })
}

function Group({
  groupKey,
  id,
  label,
  collapsed,
  onToggle,
  unread,
  section,
  onRename,
  children,
}: {
  groupKey: string
  id: string
  label: string
  collapsed: boolean
  onToggle: () => void
  unread: boolean
  /** Set for a section the person made: it can be renamed and removed. */
  section?: ConversationGroup['section']
  onRename: () => void
  children: ReactNode
}) {
  const { t } = useTranslation('conversations')
  const Chevron = collapsed ? ChevronRight : ChevronDown
  const [branch] = useState(() => `conversations-${id}`)
  const arranging = useSidebarArrangement()
  const menu = useRowMenu()
  const list = arranging?.arrangement.conversationGroups
  const sortable = useSortable({
    kind: 'conversationGroup',
    scope: 'groups',
    id: groupKey,
    label,
    enabled: Boolean(arranging?.canDrag),
    onMove: (key, placement, label) =>
      arranging?.place('conversationGroup', list!, key, placement, label),
  })
  return (
    <div className={cn('relative grid min-w-0 gap-px', sortable.indicator)} {...sortable.target}>
      <div className="group/row relative" {...(arranging ? menu.rowProps : {})}>
        <button
          type="button"
          aria-expanded={!collapsed}
          aria-controls={branch}
          onClick={onToggle}
          {...sortable.handle}
          className={cn(
            rowClasses,
            'mt-1 w-full cursor-pointer text-left text-xs text-fg-subtle',
            unread && collapsed && 'font-semibold text-fg',
          )}
        >
          <Chevron aria-hidden className="-mr-0.75 -ml-0.5 size-3.5" />
          <span className="min-w-0 flex-1 truncate">{label}</span>
        </button>
        {arranging && list ? (
          <ArrangeMenu
            open={menu.open}
            onOpenChange={menu.setOpen}
            kind="conversationGroup"
            list={list}
            id={groupKey}
            name={label}
            touch={Boolean(section)}
            className="top-[calc(50%+2px)]"
          >
            {section
              ? (later) => <SectionItems section={section} onRename={() => later(onRename)} />
              : null}
          </ArrangeMenu>
        ) : null}
      </div>
      {collapsed ? null : (
        <div id={branch} className="grid gap-px">
          {section && !section.ids.length ? (
            <p className="py-1 pr-2 pl-6.5 text-xs text-fg-subtle">{t('sections.empty')}</p>
          ) : null}
          {children}
        </div>
      )}
    </div>
  )
}

/** A conversation row: dragged within its group, with its "…" to move or hide it. */
function ArrangedRow({
  group,
  id,
  name,
  onNewSection,
  children,
}: {
  group: ConversationGroup
  id: string
  name: string
  onNewSection: () => void
  children: (
    handle: ReturnType<typeof useSortable>['handle'] | Record<string, never>,
    yields: string,
  ) => ReactNode
}) {
  const arranging = useSidebarArrangement()
  const menu = useRowMenu()
  const list = arranging?.arrangement.conversations[group.key]
  const sortable = useSortable({
    kind: 'conversation',
    scope: group.key,
    id,
    label: name,
    enabled: Boolean(arranging?.canDrag),
    onMove: (key, placement, label) =>
      arranging?.place('conversation', list!, key, placement, label),
  })
  if (!arranging || !list) return children({}, '')
  return (
    <div
      className={cn('group/row relative min-w-0', sortable.indicator)}
      {...sortable.target}
      {...menu.rowProps}
    >
      {children(sortable.handle, yieldsToActions)}
      <ArrangeMenu
        open={menu.open}
        onOpenChange={menu.setOpen}
        kind="conversation"
        list={list}
        id={id}
        name={name}
        hideAs="conversation"
      >
        {(later) => (
          <>
            <MoveToSection id={id} name={name} onNew={() => later(onNewSection)} />
            <OpenBesideItem path={paths.messageThread(id)} />
            <FavouriteMenuItem target={{ kind: 'conversation', target_id: id }} name={name} />
          </>
        )}
      </ArrangeMenu>
    </div>
  )
}

const LEVEL_DOT: Record<string, string> = {
  public: 'border-level-public',
  internal: 'border-level-internal',
  restricted: 'border-level-restricted',
  confidential: 'border-level-confidential',
}

/**
 * A channel's level when it differs from its project's: a hollow dot, named in a tooltip. Hollow,
 * so that a warm level never reads as a second unread badge.
 */
function LevelDot({ level }: { level: Level }) {
  const { t } = useTranslation()
  const name = levelName(level, t)
  const key = defaultLevelKey(level)
  return (
    <Tooltip content={name}>
      <span className="inline-grid size-4 shrink-0 place-items-center">
        <i
          aria-hidden
          className={cn('size-1.5 rounded-full border-[1.5px]', key && LEVEL_DOT[key])}
          style={key ? undefined : { borderColor: level.color }}
        />
        <span className="sr-only">{name}</span>
      </span>
    </Tooltip>
  )
}
