import { BellOff } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { Avatar } from '@/components/ui/Avatar'
import { Badge } from '@/components/ui/Badge'
import { toggleTabClasses } from '@/components/ui/Tabs'
import { cn } from '@/lib/cn'
import { useCommonWorkspaces } from '../global/api'
import type { GlobalThread } from '../global/api'
import { PersonProfileTrigger } from '../global/PersonProfile'
import type { ProfilePerson } from '../global/PersonProfile'

export type ConversationTab = 'messages' | 'files' | 'pinned'

/**
 * Under the top bar, which already names the conversation: what can be looked at in it, and
 * where it belongs. For a direct conversation, the way to the other person's profile.
 */
export function ConversationBar({
  thread,
  title,
  peer,
  tab,
  onTab,
  onProfile,
}: {
  thread: GlobalThread
  title: string
  peer: ProfilePerson | undefined
  tab: ConversationTab
  onTab: (tab: ConversationTab) => void
  onProfile: (person: ProfilePerson) => void
}) {
  const { t } = useTranslation('conversations')
  const common = useCommonWorkspaces(peer?.id)
  const context =
    thread.target.kind === 'channel'
      ? [thread.sources[0]?.workspace_name, thread.project_name].filter(Boolean).join(' / ')
      : thread.group_workspaces.length
        ? t('global.groupCommon', { names: thread.group_workspaces.join(', ') })
        : common.data?.length
          ? t('global.inCommon', { names: common.data.map((space) => space.name).join(', ') })
          : common.data
            ? t('global.noCommon')
            : null
  const guest = common.data?.some((space) => space.role === 'guest')

  return (
    <header className="flex shrink-0 items-center gap-4 border-b border-glass-divider px-4 sm:px-5">
      <h1 className="sr-only">{title}</h1>
      <div role="group" aria-label={t('view.tabs')} className="flex shrink-0 gap-5">
        {(['messages', 'files', 'pinned'] as const).map((value) => (
          <button
            key={value}
            type="button"
            aria-pressed={tab === value}
            onClick={() => onTab(value)}
            className={toggleTabClasses}
          >
            {t(`view.tab.${value}`)}
          </button>
        ))}
      </div>
      <div className="ml-auto flex min-w-0 items-center gap-2 text-xs text-fg-subtle">
        {thread.muted_in && (
          <BellOff
            role="img"
            aria-label={t('global.mutedStatus')}
            className="size-3.5 shrink-0 text-fg-muted"
          />
        )}
        {context && (
          <span className={cn('min-w-0 truncate', peer && 'hidden sm:block')}>{context}</span>
        )}
        {guest && <Badge>{t('global.roles.guest')}</Badge>}
        {peer && (
          <PersonProfileTrigger
            person={peer}
            onProfile={onProfile}
            className="inline-flex h-7 shrink-0 cursor-pointer items-center gap-1.5 rounded-sm px-1.5 text-sm font-medium text-fg-muted hover:bg-subtle hover:text-fg"
          >
            <Avatar name={peer.name} userId={peer.id} size="xs" decorative />
            {t('global.profile')}
          </PersonProfileTrigger>
        )}
      </div>
    </header>
  )
}
