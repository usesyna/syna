import {
  Ban,
  Bell,
  BellOff,
  CheckCheck,
  Info,
  Lock,
  LogOut,
  MoreHorizontal,
  Search,
} from 'lucide-react'
import { useState } from 'react'
import { useGlobalPreferences } from '../global/api'
import type { GlobalThread } from '../global/api'
import { useTranslation } from 'react-i18next'
import { OpenBesideItem } from '@/features/beside/OpenBesideItem'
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
import { Tooltip } from '@/components/ui/Tooltip'
import { TopBarSlot } from '@/features/shell/WorkspaceContext'
import { FavouritesProvider, FavouriteStar } from '@/features/sidebar/FavouriteControls'
import { useFavouriteActions } from '@/features/sidebar/favouritesApi'
import { useCurrentWorkspace } from '@/features/shell/WorkspaceContext'
import { paths } from '@/lib/paths'
import { useToast } from '@/lib/toast'
import { useLeaveConversation } from '../api'
import type { Conversation, Member, NotifyLevel } from '../api'
import { ConversationDetails } from '../manage/ConversationDetails'
import type { DetailsTab } from '../manage/ConversationDetails'
import type { PeopleDirectory } from '../people'
import { othersOf } from '../names'
import { PresenceDot } from '../presence/PresenceDot'
import { StatusEmoji, untilText } from '@/features/account/status/PersonStatus'
import { RetentionChip } from '@/features/retention/ConversationRetention'
import { useIsBlocked } from '@/features/blocks/api'
import { BlockDialog, useUnblock } from '@/features/blocks/Blocking'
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
}: HeaderProps) {
  const { t } = useTranslation('conversations')
  const { t: tBlocks } = useTranslation('blocks')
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

  const blocked = useIsBlocked()(peer)
  const { unblock } = useUnblock()
  const [blocking, setBlocking] = useState(false)
  // A deleted account, or who left, is nobody to block.
  const known = peer && people.person(peer) ? { id: peer, name: people.name(peer) ?? title } : null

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
            <RetentionChip conversationId={conversation.id} />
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
        {global.thread.writable && !blocked && (
          <CallIconButton call={call} className="hidden sm:inline-flex" />
        )}
        <IconButton label={t('header.search')} icon={<Search aria-hidden />} onClick={onSearch} />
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
              {global.thread.writable && !blocked && (
                <StartCallMenuItem call={call} className="sm:hidden" />
              )}
              <DropdownMenuItem icon={<Info aria-hidden />} onSelect={() => setDetails('about')}>
                {t('header.details')}
              </DropdownMenuItem>
              <OpenBesideItem path={paths.messageThread(conversation.id)} />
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
              {known ? (
                <>
                  <DropdownMenuSeparator />
                  <DropdownMenuItem
                    icon={<Ban aria-hidden />}
                    onSelect={() => (blocked ? unblock(known) : setBlocking(true))}
                  >
                    {tBlocks(blocked ? 'unblock' : 'block')}
                  </DropdownMenuItem>
                </>
              ) : null}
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
      {blocking && known ? <BlockDialog person={known} onClose={() => setBlocking(false)} /> : null}
      {details ? (
        <ConversationDetails
          conversation={conversation}
          anchor={global.anchor}
          sourceIds={global.thread.sources.map((source) => source.conversation_id)}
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
