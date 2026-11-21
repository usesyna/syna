import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { ListLoading } from '@/components/ListLoading'
import { LoadError } from '@/components/LoadError'
import { Select } from '@/components/ui/Input'
import { useConversations, useSetPreferences } from '@/features/conversations/api'
import type { Conversation, NotifyLevel } from '@/features/conversations/api'
import { conversationTitle } from '@/features/conversations/names'
import { usePeopleDirectory } from '@/features/conversations/people'
import type { PeopleDirectory } from '@/features/conversations/people'
import { useCurrentWorkspace } from '@/features/shell/WorkspaceContext'
import { errorMessage } from '@/api/errors'
import { paths } from '@/lib/paths'
import { useToast } from '@/lib/toast'

/** What each conversation notifies about, in one place. */
export function ConversationLevels() {
  const { t } = useTranslation('notifications')
  const workspace = useCurrentWorkspace()
  const people = usePeopleDirectory()
  const conversations = useConversations(workspace.id)
  const tConversations = useTranslation('conversations').t

  if (conversations.isPending) return <ListLoading rows={3} />
  if (conversations.isError) {
    return (
      <LoadError
        error={conversations.error}
        onRetry={() => void conversations.refetch()}
        className="p-0 sm:p-0"
      />
    )
  }
  const joined = conversations.data
    .filter((conversation) => conversation.membership && !conversation.archived_at)
    .sort((a, b) =>
      conversationTitle(a, people, tConversations).localeCompare(
        conversationTitle(b, people, tConversations),
      ),
    )
  if (joined.length === 0) {
    return <p className="text-sm text-fg-muted">{t('settings.levels.empty')}</p>
  }
  return (
    <div className="grid gap-3">
      <p className="max-w-[60ch] text-sm text-fg-muted">
        {t('settings.levels.body', { name: workspace.name })}
      </p>
      <ul className="max-w-[34rem] divide-y divide-border border-y border-border">
        {joined.map((conversation) => (
          <Level key={conversation.id} conversation={conversation} people={people} />
        ))}
      </ul>
    </div>
  )
}

function Level({ conversation, people }: { conversation: Conversation; people: PeopleDirectory }) {
  const { t } = useTranslation('notifications')
  const tConversations = useTranslation('conversations').t
  const notify = useToast()
  const set = useSetPreferences(conversation.id)
  const title = conversationTitle(conversation, people, tConversations)
  const membership = conversation.membership!
  const muted = membership.muted
  return (
    <li className="flex items-center gap-3 py-2">
      <Link
        to={paths.conversation(people.workspaceSlug, conversation.id)}
        className="min-w-0 flex-1 truncate text-sm font-medium hover:underline"
      >
        {conversation.kind === 'channel' ? `# ${title}` : title}
        {muted ? (
          <span className="ml-2 text-xs font-normal text-fg-subtle">
            {t('settings.levels.muted')}
          </span>
        ) : null}
      </Link>
      <Select
        aria-label={t('settings.levels.for', { name: title })}
        className="w-48 shrink-0"
        value={membership.notify}
        disabled={set.isPending}
        aria-busy={set.isPending}
        onChange={(event) =>
          set.mutate(
            { notify: event.target.value as NotifyLevel },
            {
              onError: (error) =>
                notify({
                  tone: 'error',
                  title: t('settings.saveFailed'),
                  description: errorMessage(error),
                }),
            },
          )
        }
      >
        <option value="all">{t('settings.levels.all')}</option>
        <option value="mentions">{t('settings.levels.mentions')}</option>
        <option value="nothing">{t('settings.levels.nothing')}</option>
      </Select>
    </li>
  )
}
