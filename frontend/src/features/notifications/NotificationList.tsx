import { CheckCheck, Settings2 } from 'lucide-react'
import { useMemo, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { Button } from '@/components/ui/Button'
import { EmptyState } from '@/components/ui/EmptyState'
import { SegmentedControl } from '@/components/ui/SegmentedControl'
import { ListLoading } from '@/components/ListLoading'
import { LoadError } from '@/components/LoadError'
import { dayKey, dayLabel } from '@/features/conversations/time'
import { cn } from '@/lib/cn'
import { paths } from '@/lib/paths'
import { useWorkspaces } from '@/api/hooks'
import type { Workspace } from '@/api/hooks'
import {
  unreadSplit,
  useMarkAllRead,
  useNotificationCentre,
  useNotificationCounts,
  useSetRead,
} from './api'
import type { CentreItem } from './api'
import { NotificationRow } from './NotificationRow'

type View = 'all' | 'unread'
type Scope = 'all' | 'here'

/**
 * The notifications of all the person's workspaces, or of the current one, grouped
 * by day, with the controls that matter: unread only, mark all as read, and a way to the settings.
 * Shared by the popover of the bell and by the page a phone opens.
 */
export function NotificationList({
  workspace,
  onNavigate,
  className,
  headerClassName,
  showTitle = true,
}: {
  workspace: Workspace
  /** Called after a notification was opened, to close a floating layer. */
  onNavigate?: () => void
  className?: string
  headerClassName?: string
  /** False on the page, which has its own title. */
  showTitle?: boolean
}) {
  const { t, i18n } = useTranslation('notifications')
  const tConversations = useTranslation('conversations').t
  const [view, setView] = useState<View>('all')
  const [scope, setScope] = useState<Scope>('all')
  const workspaces = useWorkspaces()
  const everywhere = scope === 'all'
  const centre = useNotificationCentre(everywhere ? null : workspace.id, view === 'unread')
  const counts = useNotificationCounts()
  const setRead = useSetRead()
  const markAll = useMarkAllRead()

  const items = useMemo(() => centre.data?.pages.flatMap((page) => page.items) ?? [], [centre.data])
  const split = unreadSplit(counts.data, workspace.id)
  const unread =
    (everywhere ? counts.data?.total : split?.here) ?? centre.data?.pages[0]?.unread_count ?? 0

  const days = useMemo(() => {
    const groups: { key: string; label: string; items: CentreItem[] }[] = []
    for (const item of items) {
      const key = dayKey(item.created_at)
      const last = groups.at(-1)
      if (last?.key === key) last.items.push(item)
      else
        groups.push({
          key,
          label: dayLabel(item.created_at, i18n.language, tConversations),
          items: [item],
        })
    }
    return groups
  }, [items, i18n.language, tConversations])

  function open(item: CentreItem) {
    if (!item.read_at) setRead.mutate({ id: item.id, read: true })
    onNavigate?.()
  }

  return (
    <div className={cn('flex min-h-0 flex-col', className)}>
      <div
        className={cn(
          'flex flex-wrap items-center gap-x-3 gap-y-2 border-b border-glass-divider px-4 py-3',
          headerClassName,
        )}
      >
        {showTitle ? (
          <h2 className="font-display text-md font-semibold tracking-heading">{t('title')}</h2>
        ) : null}
        {workspaces.length > 1 ? (
          <SegmentedControl<Scope>
            label={t('scope.label')}
            value={scope}
            onValueChange={setScope}
            options={[
              { value: 'all', label: t('scope.all') },
              { value: 'here', label: t('scope.here') },
            ]}
          />
        ) : null}
        <SegmentedControl<View>
          label={t('view.label')}
          value={view}
          onValueChange={setView}
          options={[
            { value: 'all', label: t('view.all') },
            { value: 'unread', label: t('view.unread') },
          ]}
          className="ml-auto"
        />
        <Button
          size="sm"
          variant="ghost"
          disabled={unread === 0 || markAll.isPending}
          onClick={() => markAll.mutate(everywhere ? {} : { workspace_id: workspace.id })}
        >
          <CheckCheck aria-hidden />
          {t('markAll')}
        </Button>
      </div>

      <div className="min-h-0 flex-1 overflow-y-auto px-1.5 py-1.5">
        {centre.isPending ? (
          <ListLoading rows={5} className="px-3" />
        ) : centre.isError ? (
          <LoadError error={centre.error} onRetry={() => void centre.refetch()} className="p-3" />
        ) : items.length === 0 ? (
          <EmptyState
            className="px-4 py-8"
            title={view === 'unread' ? t('empty.unreadTitle') : t('empty.title')}
            description={view === 'unread' ? t('empty.unreadBody') : t('empty.body')}
          />
        ) : (
          <>
            {days.map((day) => (
              <section key={day.key} aria-label={day.label}>
                <h3 className="px-3 pt-3 pb-1 text-xs font-semibold text-fg-subtle first:pt-1.5">
                  {day.label}
                </h3>
                <ul>
                  {day.items.map((item) => (
                    <li key={item.id}>
                      <NotificationRow
                        item={item}
                        onOpen={open}
                        workspaceName={
                          everywhere && workspaces.length > 1
                            ? workspaces.find((w) => w.id === item.workspace_id)?.name
                            : undefined
                        }
                      />
                    </li>
                  ))}
                </ul>
              </section>
            ))}
            {centre.hasNextPage ? (
              <div className="grid justify-items-center py-2">
                <Button
                  size="sm"
                  variant="ghost"
                  loading={centre.isFetchingNextPage}
                  onClick={() => void centre.fetchNextPage()}
                >
                  {t('more')}
                </Button>
              </div>
            ) : null}
          </>
        )}
      </div>

      <div className="flex items-center gap-3 border-t border-glass-divider px-4 py-2.5 text-xs text-fg-subtle">
        {!everywhere && split && split.elsewhere > 0 ? (
          <span>{t('elsewhere', { count: split.elsewhere })}</span>
        ) : null}
        <Link
          to={paths.notificationSettings}
          onClick={onNavigate}
          className="ml-auto inline-flex items-center gap-1 rounded-xs font-semibold text-secondary-text hover:underline focus-visible:shadow-focus focus-visible:outline-none"
        >
          <Settings2 aria-hidden className="size-3" />
          {t('settingsLink')}
        </Link>
      </div>
    </div>
  )
}
