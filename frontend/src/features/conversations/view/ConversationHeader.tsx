import {
  Bell,
  BellOff,
  CheckCheck,
  Info,
  Lock,
  LogOut,
  MoreHorizontal,
  Pin,
  Search,
} from 'lucide-react'
import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { api, unwrap } from '@/api/client'
import { globalKeys, useGlobalPreferences } from '../global/api'
import type { GlobalThread } from '../global/api'
import { useTranslation } from 'react-i18next'
import { useNavigate } from 'react-router'
import { errorMessage } from '@/api/errors'
import type { Level, Project } from '@/api/hooks'
import { LevelTag } from '@/components/LevelTag'
import { Badge } from '@/components/ui/Badge'
import { AvatarStack } from '@/components/ui/Avatar'
import { IconButton } from '@/components/ui/Button'
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuRadioGroup,
  DropdownMenuRadioItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from '@/components/ui/DropdownMenu'
import { iconXs } from '@/components/ui/icon'
import { Popover, PopoverContent, PopoverTrigger } from '@/components/ui/Popover'
import { Skeleton } from '@/components/ui/Skeleton'
import { Tooltip } from '@/components/ui/Tooltip'
import { TopBarSlot } from '@/features/shell/WorkspaceContext'
import { FavouritesProvider, FavouriteStar } from '@/features/sidebar/FavouriteControls'
import { useFavouriteActions } from '@/features/sidebar/favouritesApi'
import { useCurrentWorkspace } from '@/features/shell/WorkspaceContext'
import { paths } from '@/lib/paths'
import { useToast } from '@/lib/toast'
import { useLeaveConversation } from '../api'
import type { Conversation, Member, Message, NotifyLevel } from '../api'
import { ConversationDetails } from '../manage/ConversationDetails'
import type { DetailsTab } from '../manage/ConversationDetails'
import { MessageBody } from '../message/MessageBody'
import { AuthorName } from '../message/author'
import type { PeopleDirectory } from '../people'
import { formatTime } from '../time'
import { othersOf } from '../names'
import { PresenceDot } from '../presence/PresenceDot'
import { StatusEmoji, untilText } from '@/features/account/status/PersonStatus'
import { CallIconButton, StartCallMenuItem, useStartCall } from '@/features/calls/StartCall'

interface HeaderProps {
  conversation: Conversation
  title: string
  audience: string
  project: Project | undefined
  level: Level | undefined
  members: Member[] | undefined
  people: PeopleDirectory
  global: { anchor: string; thread: GlobalThread; onRead: () => void }
  onSearch: () => void
  onJump: (message: Message) => void
}

/** What sits in the top bar for a conversation: who can read it, its people, its actions. */
export function ConversationHeader({
  conversation,
  title,
  audience,
  project,
  level,
  members,
  people,
  global,
  onSearch,
  onJump,
}: HeaderProps) {
  const { t } = useTranslation('conversations')
  const navigate = useNavigate()
  const notify = useToast()
  const [details, setDetails] = useState<DetailsTab | null>(null)
  const preferences = useGlobalPreferences(global.anchor)
  const workspace = useCurrentWorkspace()
  const favourites = useFavouriteActions(workspace.role === 'guest' ? undefined : workspace.id)
  const leave = useLeaveConversation(conversation)
  const call = useStartCall(conversation)
  const membership = conversation.membership
  const muted = Boolean(global.thread.muted_in)
  const showLevel = conversation.kind === 'channel' && level
  const others = othersOf(conversation, people.me)
  const peer = conversation.kind === 'direct' && others.length === 1 ? others[0]! : null

  const memberPeople = (members ?? []).slice(0, 3).map((member) => ({
    name: people.name(member.user_id) ?? t('people.someone'),
    userId: member.user_id,
  }))

  const setPreference = (body: { notify?: NotifyLevel; muted?: boolean }) =>
    preferences.mutate(body, {
      onError: (error) =>
        notify({
          tone: 'error',
          title: t('header.preferencesFailed'),
          description: errorMessage(error),
        }),
    })

  return (
    <>
      <TopBarSlot slot="level">
        <Tooltip content={audience}>
          <button
            type="button"
            onClick={() => setDetails('about')}
            aria-label={t('header.audience', { audience })}
            className="inline-flex shrink-0 cursor-pointer items-center gap-1.5 rounded-xs"
          >
            {showLevel ? <LevelTag level={level} /> : null}
            {conversation.is_private ? (
              <Badge icon={<Lock aria-hidden className={iconXs} />}>{t('header.private')}</Badge>
            ) : null}
          </button>
        </Tooltip>
        {conversation.topic ? (
          // The topic takes only the room left over: the name of the conversation keeps its own.
          <div className="hidden min-w-0 flex-1 basis-0 md:flex">
            <button
              type="button"
              onClick={() => setDetails('about')}
              className="min-w-0 cursor-pointer truncate text-sm text-fg-subtle hover:text-fg-muted"
            >
              {conversation.topic}
            </button>
          </div>
        ) : null}
      </TopBarSlot>
      <TopBarSlot slot="presence">
        {peer ? <PeerPresence people={people} userId={peer} /> : null}
        {conversation.kind !== 'direct' && members ? (
          <button
            type="button"
            onClick={() => setDetails('members')}
            aria-label={t('header.members', { count: members.length })}
            className="inline-flex cursor-pointer items-center gap-1.5 rounded-sm px-1 py-0.5 text-xs font-semibold text-fg-subtle hover:bg-subtle"
          >
            <AvatarStack people={memberPeople} size="sm" max={3} />
            <span className="tabular-nums">{members.length}</span>
          </button>
        ) : null}
      </TopBarSlot>
      <TopBarSlot slot="actions">
        <FavouritesProvider value={favourites}>
          <FavouriteStar target={{ kind: 'conversation', target_id: global.anchor }} name={title} />
        </FavouritesProvider>
        {global.thread.writable && <CallIconButton call={call} className="hidden sm:inline-flex" />}
        <IconButton label={t('header.search')} icon={<Search aria-hidden />} onClick={onSearch} />
        <PinsButton anchor={global.anchor} people={people} onJump={onJump} />
        <IconButton
          label={t('header.details')}
          icon={<Info aria-hidden />}
          onClick={() => setDetails('about')}
          className="hidden sm:inline-flex"
        />
        {membership ? (
          <DropdownMenu>
            <DropdownMenuTrigger asChild>
              <IconButton label={t('header.more')} icon={<MoreHorizontal aria-hidden />} />
            </DropdownMenuTrigger>
            <DropdownMenuContent align="end" className="w-64">
              {global.thread.writable && <StartCallMenuItem call={call} className="sm:hidden" />}
              <DropdownMenuItem icon={<Info aria-hidden />} onSelect={() => setDetails('about')}>
                {t('header.details')}
              </DropdownMenuItem>
              <DropdownMenuItem icon={<CheckCheck aria-hidden />} onSelect={global.onRead}>
                {t('header.markRead')}
              </DropdownMenuItem>
              <DropdownMenuSeparator />
              <DropdownMenuLabel>{t('header.notify')}</DropdownMenuLabel>
              <DropdownMenuRadioGroup
                value={global.thread.notify ?? membership.notify}
                onValueChange={(value) => setPreference({ notify: value as NotifyLevel })}
              >
                {(['all', 'mentions', 'nothing'] as const).map((value) => (
                  <DropdownMenuRadioItem key={value} value={value}>
                    {t(`notify.${value}`)}
                  </DropdownMenuRadioItem>
                ))}
              </DropdownMenuRadioGroup>
              <DropdownMenuItem
                icon={muted ? <Bell aria-hidden /> : <BellOff aria-hidden />}
                onSelect={() => setPreference({ muted: !muted })}
              >
                {muted ? t('header.unmute') : t('header.mute')}
              </DropdownMenuItem>
              {conversation.kind === 'channel' ? (
                <>
                  <DropdownMenuSeparator />
                  <DropdownMenuItem
                    danger
                    icon={<LogOut aria-hidden />}
                    onSelect={() =>
                      leave.mutate(undefined, {
                        onSuccess: () => {
                          notify({ title: t('header.left', { name: title }) })
                          void navigate(paths.allMessages())
                        },
                        onError: (error) =>
                          notify({
                            tone: 'error',
                            title: t('header.leaveFailed'),
                            description: errorMessage(error),
                          }),
                      })
                    }
                  >
                    {t('header.leave')}
                  </DropdownMenuItem>
                </>
              ) : null}
            </DropdownMenuContent>
          </DropdownMenu>
        ) : null}
      </TopBarSlot>
      {call.dialog}
      {details ? (
        <ConversationDetails
          conversation={conversation}
          title={title}
          audience={audience}
          project={project}
          level={level}
          people={people}
          tab={details}
          onTabChange={setDetails}
          onClose={() => setDetails(null)}
        />
      ) : null}
    </>
  )
}

function PinsButton({
  anchor,
  people,
  onJump,
}: {
  anchor: string
  people: PeopleDirectory
  onJump: (message: Message) => void
}) {
  const { t, i18n } = useTranslation('conversations')
  const [open, setOpen] = useState(false)
  const pins = useQuery({
    queryKey: globalKeys.pins(anchor),
    enabled: open,
    queryFn: () =>
      unwrap(
        api.GET('/api/v1/global-messages/conversations/{conversation_id}/pins', {
          params: { path: { conversation_id: anchor } },
        }),
      ),
  })
  return (
    <Popover open={open} onOpenChange={setOpen}>
      <PopoverTrigger asChild>
        <IconButton label={t('pins.title')} icon={<Pin aria-hidden />} />
      </PopoverTrigger>
      <PopoverContent align="end" className="w-96 p-0">
        <h3 className="border-b border-border px-3 py-2 text-xs font-semibold text-fg-subtle">
          {t('pins.title')}
        </h3>
        <div className="max-h-96 overflow-y-auto">
          {pins.isPending ? (
            <div className="grid gap-2 p-3">
              <Skeleton className="w-3/4" />
              <Skeleton className="w-1/2" />
            </div>
          ) : pins.isError ? (
            <p className="p-3 text-sm text-danger-text">{errorMessage(pins.error)}</p>
          ) : pins.data.length === 0 ? (
            <p className="px-3 py-4 text-sm text-fg-subtle">{t('pins.empty')}</p>
          ) : (
            <ul className="divide-y divide-border">
              {pins.data.map((message) => (
                <li key={message.id}>
                  <button
                    type="button"
                    onClick={() => {
                      setOpen(false)
                      onJump(message)
                    }}
                    className="block w-full cursor-pointer px-3 py-2 text-left hover:bg-subtle"
                  >
                    <span className="flex items-baseline gap-2 text-xs text-fg-subtle">
                      <AuthorName message={message} className="text-fg" />
                      {formatTime(message.created_at, i18n.language)}
                    </span>
                    {message.body ? (
                      <MessageBody
                        body={message.body}
                        withheld={message.withheld}
                        me={people.me}
                        className="line-clamp-3 text-sm"
                      />
                    ) : null}
                  </button>
                </li>
              ))}
            </ul>
          )}
        </div>
      </PopoverContent>
    </Popover>
  )
}

/** The other person of a direct conversation: how they show, their status, their pause. */
function PeerPresence({ people, userId }: { people: PeopleDirectory; userId: string }) {
  const { t } = useTranslation('conversations')
  const { t: tAccount, i18n } = useTranslation('account')
  const presence = people.presence(userId)
  const status = people.status(userId)
  const paused = people.paused(userId)
  return (
    <span className="hidden min-w-0 items-center gap-1.5 text-xs text-fg-subtle sm:inline-flex">
      <PresenceDot presence={presence} paused={Boolean(paused)} />
      <span className="shrink-0">{t(`presence.${presence}`)}</span>
      {status ? (
        <>
          <span aria-hidden>·</span>
          <StatusEmoji status={status} />
          {status.text ? <span className="min-w-0 truncate">{status.text}</span> : null}
        </>
      ) : null}
      {paused ? (
        <span className="shrink-0">
          · {tAccount('menu.pausedUntil', { until: untilText(tAccount, paused, i18n.language) })}
        </span>
      ) : null}
    </span>
  )
}
