import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useCallback, useEffect, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { useRealtime } from '@/api/RealtimeProvider'
import { api, unwrap } from '@/api/client'
import { Button } from '@/components/ui/Button'
import { DotSeparator } from '@/components/ui/Citation'
import { Popover, PopoverContent, PopoverTrigger } from '@/components/ui/Popover'
import { Skeleton } from '@/components/ui/Skeleton'
import { itemLabel } from '@/features/memories/describe'
import { pagePaths } from '@/features/pages/paths'
import { fullDate, timeAgo } from '@/features/pages/time'
import { formatNumber } from '@/lib/format'
import { paths } from '@/lib/paths'

type ActivityKind = 'pages' | 'facts'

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
  const refresh = useCallback(
    () => void client.invalidateQueries({ queryKey: activityKey(projectId) }),
    [client, projectId],
  )
  const summary = useRef<HTMLDivElement>(null)
  const inView = useRef(true)
  const editTimer = useRef<ReturnType<typeof setTimeout>>(undefined)
  const visible = () => inView.current && document.visibilityState === 'visible'

  function onEdit(event: { project_id: string }) {
    if (event.project_id !== projectId || !visible()) return
    clearTimeout(editTimer.current)
    editTimer.current = setTimeout(() => {
      if (visible()) refresh()
    }, editDebounceMs)
  }
  useRealtime('page.changed', onEdit)
  useRealtime('fact.changed', onEdit)
  useEffect(() => {
    const cancel = () => clearTimeout(editTimer.current)
    const onVisibilityChange = () => {
      if (document.visibilityState !== 'visible') cancel()
    }
    const observer =
      typeof IntersectionObserver === 'undefined'
        ? undefined
        : new IntersectionObserver(([entry]) => {
            if (!entry) return
            inView.current = entry.isIntersecting
            if (!entry.isIntersecting) cancel()
          })
    if (summary.current) observer?.observe(summary.current)
    document.addEventListener('visibilitychange', onVisibilityChange)
    return () => {
      cancel()
      observer?.disconnect()
      document.removeEventListener('visibilitychange', onVisibilityChange)
    }
  }, [projectId])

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
    refetchOnWindowFocus: 'always',
  })
  useEffect(() => {
    window.addEventListener('focus', refresh)
    return () => window.removeEventListener('focus', refresh)
  }, [refresh])
  const refreshAfter = activity.data?.refresh_after_ms
  const updatedAt = activity.dataUpdatedAt
  useEffect(() => {
    if (refreshAfter == null) return
    const timer = setTimeout(refresh, Math.max(0, updatedAt + refreshAfter - Date.now()))
    return () => clearTimeout(timer)
  }, [refresh, refreshAfter, updatedAt])
  const counts = [
    ['pages', activity.data?.pages_updated ?? 0],
    ['facts', activity.data?.facts_verified ?? 0],
  ] as const

  return (
    <div
      ref={summary}
      className="mb-5 flex min-h-(--control-sm) flex-wrap items-center gap-x-2 text-sm text-fg-muted"
    >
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
    refetchOnWindowFocus: 'always',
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
            {details.data.items.map((item) => (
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
            ))}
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
