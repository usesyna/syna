import { BellOff, GitMerge, Hash, Lock, PanelRight, Users } from 'lucide-react'
import { useId, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Avatar } from '@/components/ui/Avatar'
import { Button, IconButton } from '@/components/ui/Button'
import { errorMessage } from '@/api/errors'
import { useToast } from '@/lib/toast'
import { useCommonWorkspaces, useGlobalPreferences } from './api'
import type { GlobalThread } from './api'
import { PersonProfileTrigger } from './PersonProfile'
import type { ProfilePerson } from './PersonProfile'

export function ThreadHeading({
  thread,
  title,
  peer,
  onProfile,
}: {
  thread: GlobalThread
  title: string
  peer: ProfilePerson | undefined
  onProfile: (person: ProfilePerson) => void
}) {
  const { t } = useTranslation('conversations')
  const common = useCommonWorkspaces(peer?.id)
  const channel = thread.target.kind === 'channel'
  const Icon = channel ? (thread.target.is_private ? Lock : Hash) : Users
  const context = channel
    ? [thread.sources[0]?.workspace_name, thread.project_name].filter(Boolean).join(' · ')
    : thread.group_workspaces.length
      ? t('global.groupCommon', { names: thread.group_workspaces.join(', ') })
      : common.data?.length
        ? t('global.inCommon', { names: common.data.map((space) => space.name).join(', ') })
        : common.data
          ? t('global.noCommon')
          : null
  const guest = common.data?.some((space) => space.role === 'guest')

  return (
    <header className="flex shrink-0 items-center gap-3 border-b border-glass-divider px-4 py-2">
      {peer ? (
        <Avatar name={title} userId={peer.id} decorative />
      ) : (
        <span className="grid size-8 place-items-center rounded-md bg-subtle text-fg-subtle">
          <Icon aria-hidden className="size-4" />
        </span>
      )}
      <div className="min-w-0 flex-1">
        <div className="flex min-w-0 items-center gap-2">
          <h1 className="truncate font-display text-lg font-semibold tracking-heading">
            {peer ? (
              <PersonProfileTrigger
                person={peer}
                onProfile={onProfile}
                className="cursor-pointer hover:underline"
              >
                {title}
              </PersonProfileTrigger>
            ) : (
              title
            )}
          </h1>
          {thread.muted_in && (
            <BellOff
              role="img"
              aria-label={t('global.mutedStatus')}
              className="size-4 shrink-0 text-fg-muted"
            />
          )}
        </div>
        {(context || guest) && (
          <p className="truncate text-xs text-fg-muted">
            {context}
            {guest ? ` · ${t('global.roles.guest')}` : ''}
          </p>
        )}
      </div>
      {peer && (
        <IconButton
          label={t('global.profile')}
          icon={<PanelRight />}
          onClick={() => onProfile(peer)}
        />
      )}
    </header>
  )
}

export function MergeExplanation({
  thread,
  me,
  anchor,
  title,
}: {
  thread: GlobalThread
  me: string
  anchor: string
  title: string
}) {
  const { t } = useTranslation('conversations')
  const toast = useToast()
  const preferences = useGlobalPreferences(anchor)
  const heading = useId()
  const key = `syna.messages.merge.${me}.${thread.id}`
  const [seen, setSeen] = useState(() => {
    try {
      return localStorage.getItem(key) === '1'
    } catch {
      return false
    }
  })

  if (thread.sources.length < 2 || seen) return null
  const dismiss = () => {
    setSeen(true)
    try {
      localStorage.setItem(key, '1')
    } catch {
      /* Storage is optional. */
    }
  }
  return (
    <section
      aria-labelledby={heading}
      className="max-h-[40dvh] shrink-0 overflow-y-auto border-b border-glass-divider bg-subtle px-4 py-3 text-xs text-fg-muted"
    >
      <div className="flex items-start gap-2">
        <GitMerge aria-hidden className="mt-0.5 size-4 shrink-0 text-secondary-text" />
        <div>
          <h2 id={heading} className="text-sm font-semibold text-fg">
            {t('global.mergeTitle', { name: title })}
          </h2>
          <p>
            {t('global.merge', {
              name: title,
              spaces: thread.sources.map((source) => source.workspace_name).join(', '),
            })}
          </p>
        </div>
      </div>
      <ul className="my-2 flex flex-wrap gap-2">
        {thread.sources.map((source) => (
          <li
            key={source.conversation_id}
            className="flex flex-wrap gap-x-1.5 rounded-md border border-glass-divider px-2 py-1"
          >
            <span className="font-semibold text-fg">{source.workspace_name}</span>
            <span>{t('global.mergeMessageCount', { count: source.message_count ?? 0 })}</span>
          </li>
        ))}
      </ul>
      <dl className="grid gap-x-3 gap-y-1 sm:grid-cols-[auto_1fr]">
        {(['history', 'unread', 'pinned', 'scheduled', 'notifications', 'readers'] as const).map(
          (item) => (
            <div key={item} className="sm:contents">
              <dt className="font-semibold text-fg">{t(`global.mergeDetails.${item}.label`)}</dt>
              <dd>
                {item === 'pinned'
                  ? t('global.mergeDetails.pinned.body', { count: thread.pinned_count ?? 0 })
                  : item === 'scheduled'
                    ? t('global.mergeDetails.scheduled.body', {
                        count: thread.scheduled_count ?? 0,
                      })
                    : t(`global.mergeDetails.${item}.body`)}
                {item === 'notifications' && thread.muted_in && (
                  <> {t('global.wasMuted', { space: thread.muted_in })}</>
                )}
              </dd>
            </div>
          ),
        )}
      </dl>
      <div className="mt-2 flex flex-wrap items-center gap-2">
        <Button size="xs" variant="primary" onClick={dismiss}>
          {t('global.gotIt')}
        </Button>
        {thread.muted_in && (
          <Button
            size="xs"
            variant="ghost"
            loading={preferences.isPending}
            onClick={() =>
              preferences.mutate(
                { muted: false },
                {
                  onError: (error) =>
                    toast({
                      tone: 'error',
                      title: t('header.preferencesFailed'),
                      description: errorMessage(error),
                    }),
                },
              )
            }
          >
            {t('global.restoreNotifications')}
          </Button>
        )}
      </div>
    </section>
  )
}
