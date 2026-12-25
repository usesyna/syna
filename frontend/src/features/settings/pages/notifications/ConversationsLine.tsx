import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { errorMessage } from '@/api/errors'
import { useWorkspaces } from '@/api/hooks'
import { ListLoading } from '@/components/ListLoading'
import { LoadError } from '@/components/LoadError'
import { SearchField, Select } from '@/components/ui/Input'
import {
  useAccountConversations,
  useConversations,
  useSetPreferences,
} from '@/features/conversations/api'
import type { Conversation, NotifyLevel } from '@/features/conversations/api'
import { conversationTitle } from '@/features/conversations/names'
import { usePeopleDirectory } from '@/features/conversations/people'
import type { PeopleDirectory } from '@/features/conversations/people'
import { useCurrentWorkspace } from '@/features/shell/WorkspaceContext'
import { WorkspaceScope } from '@/features/shell/WorkspaceScope'
import { paths } from '@/lib/paths'
import { useToast } from '@/lib/toast'
import { Help } from '../../lines/controls'
import { Line } from '../../lines/Line'
import { Item, Items, LineFailed } from '../pieces'
import { WhichWorkspace } from './WhichWorkspace'

const followed = (conversation: Conversation) =>
  Boolean(conversation.membership) && !conversation.archived_at

/** Whether the person chose otherwise than how a conversation starts. */
const chosen = (conversation: Conversation) =>
  conversation.membership?.notify !== (conversation.kind === 'channel' ? 'mentions' : 'all')

/** What each conversation tells the person about: the same choice as its own menu. */
export function ConversationsLine() {
  const { t } = useTranslation('settings')
  const current = useCurrentWorkspace()
  const workspaces = useWorkspaces()
  const [picked, setPicked] = useState(current.id)
  const workspace = workspaces.find((item) => item.id === picked) ?? current
  const all = useAccountConversations(workspaces.map((item) => item.id))
  if (all.isError)
    return <LineFailed id="you.conversations" query={{ error: all.error, refetch: all.refetch }} />
  const count = all.data.filter((item) => followed(item) && chosen(item)).length
  return (
    <Line
      id="you.conversations"
      value={
        all.isPending
          ? undefined
          : count
            ? t('youNotifications.conversations.chosen', { count })
            : t('youNotifications.conversations.value')
      }
    >
      <div className="grid gap-3">
        <WhichWorkspace workspaces={workspaces} value={workspace.id} onChange={setPicked} />
        <WorkspaceScope workspace={workspace} keepTitle>
          <Conversations key={workspace.id} />
        </WorkspaceScope>
      </div>
    </Line>
  )
}

const plain = (text: string) =>
  text
    .normalize('NFD')
    .replace(/\p{Diacritic}/gu, '')
    .toLowerCase()

function Conversations() {
  const { t } = useTranslation('settings')
  const { t: tOld } = useTranslation('notifications')
  const { t: tChat } = useTranslation('conversations')
  const people = usePeopleDirectory()
  const query = useConversations(useCurrentWorkspace().id)
  const [search, setSearch] = useState('')
  if (query.isPending) return <ListLoading rows={3} />
  if (query.isError)
    return (
      <LoadError error={query.error} onRetry={() => void query.refetch()} className="p-0 sm:p-0" />
    )
  const list = query.data
    .filter(followed)
    .map((conversation) => ({
      conversation,
      title: conversationTitle(conversation, people, tChat),
    }))
    .sort((a, b) => a.title.localeCompare(b.title))
  if (!list.length) return <Help>{tOld('settings.levels.empty')}</Help>
  const shown = list.filter(({ title }) => plain(title).includes(plain(search.trim())))
  return (
    <div className="grid gap-2">
      {list.length > 6 ? (
        <SearchField
          className="max-w-80"
          value={search}
          placeholder={t('youNotifications.conversations.search')}
          label={t('youNotifications.conversations.search')}
          onValueChange={setSearch}
        />
      ) : null}
      {shown.length ? (
        <Items>
          {shown.map(({ conversation, title }) => (
            <Level
              key={conversation.id}
              conversation={conversation}
              title={title}
              people={people}
            />
          ))}
        </Items>
      ) : (
        <Help>{t('youNotifications.conversations.noMatch')}</Help>
      )}
    </div>
  )
}

function Level({
  conversation,
  title,
  people,
}: {
  conversation: Conversation
  title: string
  people: PeopleDirectory
}) {
  const { t } = useTranslation('settings')
  const { t: tOld } = useTranslation('notifications')
  const notify = useToast()
  const set = useSetPreferences(conversation.id)
  const { muted, notify: level } = conversation.membership!
  const marks = [
    chosen(conversation) ? t('youNotifications.conversations.yours') : null,
    muted ? tOld('settings.levels.muted') : null,
  ].filter(Boolean)
  return (
    <Item
      title={
        <Link
          to={paths.conversation(people.workspaceSlug, conversation.id)}
          className="hover:underline"
        >
          {conversation.kind === 'channel' ? `# ${title}` : title}
        </Link>
      }
      sub={marks.length ? marks.join(', ') : undefined}
      end={
        <Select
          aria-label={t('youNotifications.conversations.for', { conversation: title })}
          className="w-52 max-[760px]:[&_select]:h-11"
          value={level}
          disabled={set.isPending}
          aria-busy={set.isPending}
          onChange={(event) =>
            set.mutate(
              { notify: event.target.value as NotifyLevel },
              {
                onError: (error) =>
                  notify({
                    tone: 'error',
                    title: tOld('settings.saveFailed'),
                    description: errorMessage(error),
                  }),
              },
            )
          }
        >
          {(['all', 'mentions', 'nothing'] as const).map((value) => (
            <option key={value} value={value}>
              {t(`youNotifications.conversations.${value}`)}
            </option>
          ))}
        </Select>
      }
    />
  )
}
