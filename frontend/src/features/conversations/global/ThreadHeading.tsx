import { GitMerge } from 'lucide-react'
import { useId, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Button } from '@/components/ui/Button'
import { errorMessage } from '@/api/errors'
import { useToast } from '@/lib/toast'
import { useGlobalPreferences } from './api'
import type { GlobalThread } from './api'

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
