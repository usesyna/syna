import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { api, unwrap } from '@/api/client'
import type { Schemas } from '@/api/client'
import { Button } from '@/components/ui/Button'
import { DotSeparator } from '@/components/ui/Citation'
import { Popover, PopoverContent, PopoverTrigger } from '@/components/ui/Popover'
import { Skeleton } from '@/components/ui/Skeleton'
import { GroupedWrites } from '@/features/audit/GroupedWrites'
import { itemLabel } from '@/features/memories/describe'
import { pagePaths } from '@/features/pages/paths'
import { fullDate, timeAgo } from '@/features/pages/time'
import { formatNumber } from '@/lib/format'
import { paths } from '@/lib/paths'
import { onProjectActivityEdited } from './activityEvents'

type ActivityKind = 'pages' | 'facts'

type ActivityItem = Schemas['ActivityItem']

interface ProjectActivityProps {
  projectId: string
  projectSlug: string
  workspaceSlug: string
}

const activityKey = (projectId: string) => ['project-activity', projectId]
const pageSize = 20
const editDebounceMs = 5_000

export function ProjectActivity({ projectId, ...scope }: ProjectActivityProps) {
  const { t, i18n } = useTranslation('projects')
  const client = useQueryClient()
  useEffect(() => {
    let editTimer: ReturnType<typeof setTimeout> | undefined
    const visible = () => document.visibilityState === 'visible'
    const refresh = () => {
      clearTimeout(editTimer)
      if (visible()) {
        void client.invalidateQueries(
          { queryKey: activityKey(projectId) },
          { cancelRefetch: false },
        )
      }
    }
    const stop = onProjectActivityEdited(projectId, () => {
      if (!visible()) return
      clearTimeout(editTimer)
      editTimer = setTimeout(refresh, editDebounceMs)
    })
    window.addEventListener('focus', refresh)
    document.addEventListener('visibilitychange', refresh)
    return () => {
      clearTimeout(editTimer)
      stop()
      window.removeEventListener('focus', refresh)
      document.removeEventListener('visibilitychange', refresh)
    }
  }, [client, projectId])

  const activity = useQuery({
    queryKey: activityKey(projectId),
    queryFn: ({ signal }) =>
      unwrap(
        api.GET('/api/v1/projects/{project_id}/activity', {
          params: { path: { project_id: projectId } },
          signal,
        }),
      ),
    gcTime: 0,
    refetchOnWindowFocus: false,
    refetchOnReconnect: false,
    refetchInterval: 60_000,
    refetchIntervalInBackground: false,
  })
  const counts = [
    ['pages', activity.data?.pages_updated ?? 0],
    ['facts', activity.data?.facts_verified ?? 0],
  ] as const

  return (
    <div className="mb-5 flex min-h-(--control-sm) flex-wrap items-center gap-x-2 text-sm text-fg-muted">
      <span>{t('activity.period')}</span>
      {activity.isPending ? (
        <span role="status">
          <Skeleton className="w-32" />
          <span className="sr-only">{t('activity.loading')}</span>
        </span>
      ) : activity.isError ? (
        <ActivityError retry={() => void activity.refetch()} />
      ) : counts.every(([, count]) => count === 0) ? (
        <>
          <DotSeparator />
          <span role="status">{t('activity.empty')}</span>
        </>
      ) : (
        counts.map(([kind, count]) =>
          count > 0 ? (
            <span key={kind} className="inline-flex items-center gap-1">
              <DotSeparator />
              <Popover>
                <PopoverTrigger asChild>
                  <Button
                    variant="ghost"
                    size="sm"
                    className="px-1.5 text-fg underline decoration-border-strong underline-offset-4"
                  >
                    {t(`activity.${kind}Count`, {
                      count,
                      formatted: formatNumber(count, i18n.language),
                    })}
                  </Button>
                </PopoverTrigger>
                <PopoverContent
                  aria-label={t(`activity.${kind}Title`)}
                  className="flex max-h-(--radix-popover-content-available-height) w-88 flex-col p-0"
                >
                  <ActivityItems kind={kind} projectId={projectId} {...scope} />
                </PopoverContent>
              </Popover>
            </span>
          ) : null,
        )
      )}
    </div>
  )
}

function ActivityError({ retry }: { retry: () => void }) {
  const { t } = useTranslation('projects')
  const { t: common } = useTranslation()
  return (
    <span role="alert" className="inline-flex flex-wrap items-center gap-x-2 text-fg-muted">
      {t('activity.error')}
      <Button variant="ghost" size="sm" onClick={retry}>
        {common('load.retry')}
      </Button>
    </span>
  )
}

function ActivityItems({
  kind,
  projectId,
  projectSlug,
  workspaceSlug,
}: ProjectActivityProps & { kind: ActivityKind }) {
  const { t, i18n } = useTranslation('projects')
  const { t: pages } = useTranslation('pages')
  const { t: memories } = useTranslation('memories')
  const [cursors, setCursors] = useState<string[]>([])
  const cursor = cursors.at(-1)
  const details = useQuery({
    queryKey: [...activityKey(projectId), kind, cursor],
    queryFn: ({ signal }) =>
      unwrap(
        api.GET('/api/v1/projects/{project_id}/activity/{kind}', {
          params: { path: { project_id: projectId, kind }, query: { cursor, limit: pageSize } },
          signal,
        }),
      ),
    gcTime: 0,
    refetchOnWindowFocus: false,
    refetchOnReconnect: false,
  })
  const next = details.isSuccess ? details.data.next_cursor : null

  return (
    <>
      <h3 className="px-3 pt-3 pb-2 font-semibold">{t(`activity.${kind}Title`)}</h3>
      <div className="min-h-0 overflow-y-auto px-2 pb-2">
        {details.isPending ? (
          <div role="status" className="space-y-3 px-1 py-2">
            <span className="sr-only">{t('activity.loading')}</span>
            <Skeleton className="w-2/3" />
            <Skeleton className="w-1/2" />
          </div>
        ) : details.isError ? (
          <ActivityError retry={() => void details.refetch()} />
        ) : details.data.items.length === 0 ? (
          <p role="status" className="px-1 py-2 text-fg-muted">
            {t(`activity.${kind}Empty`)}
          </p>
        ) : (
          <ul>
            <GroupedWrites<ActivityItem>
              items={details.data.items}
              writerOf={({ writer }) =>
                // From another server they linked, the person wrote it.
                writer && writer.agent !== 'link'
                  ? {
                      userId: writer.user_id,
                      tokenId: writer.token_id,
                      name: writer.client_name,
                      assistant: writer.agent === 'assistant',
                    }
                  : null
              }
              summary={() => kind}
              // A page stands for its latest change: another one is another write.
              eventKey={(item) => `${item.id}@${item.activity_at}`}
            >
              {(item) => (
                <li key={item.id}>
                  <Link
                    className="flex items-baseline gap-3 rounded-sm px-1 py-2 hover:bg-subtle focus-visible:outline-none focus-visible:shadow-focus"
                    to={
                      kind === 'pages'
                        ? pagePaths.page(workspaceSlug, projectSlug, item.id)
                        : paths.memory(workspaceSlug, item.id)
                    }
                  >
                    <span className="min-w-0 flex-1 [overflow-wrap:anywhere]">
                      {itemLabel(item) ||
                        (kind === 'pages' ? pages('untitled') : memories('list.untitled'))}
                    </span>
                    <time
                      className="shrink-0 text-xs text-fg-muted"
                      dateTime={item.activity_at}
                      title={fullDate(item.activity_at, i18n.language)}
                    >
                      {timeAgo(item.activity_at, i18n.language)}
                    </time>
                  </Link>
                </li>
              )}
            </GroupedWrites>
          </ul>
        )}
      </div>
      {cursors.length > 0 || next !== null ? (
        <div className="flex shrink-0 justify-between gap-2 border-t border-border px-2 py-1">
          <Button
            variant="ghost"
            size="sm"
            disabled={cursors.length === 0 || details.isPending}
            onClick={() => setCursors((previous) => previous.slice(0, -1))}
          >
            {t('activity.previous')}
          </Button>
          <Button
            variant="ghost"
            size="sm"
            disabled={next === null}
            onClick={() => next !== null && setCursors((previous) => [...previous, next])}
          >
            {t('activity.next')}
          </Button>
        </div>
      ) : null}
    </>
  )
}
