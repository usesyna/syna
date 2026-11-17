import { useQueries, useQueryClient } from '@tanstack/react-query'
import { CircleCheck, FileArchive, TriangleAlert, X } from 'lucide-react'
import { useEffect } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useLocation } from 'react-router'
import { isApiError } from '@/api/client'
import { Button, IconButton } from '@/components/ui/Button'
import { iconSm } from '@/components/ui/icon'
import { Skeleton } from '@/components/ui/Skeleton'
import { cn } from '@/lib/cn'
import { formatNumber } from '@/lib/format'
import { importQuery, isRunning } from './api'
import type { Import } from './api'
import { unfollow, useFollowing } from './following'
import type { Follow } from './following'
import { importPaths } from './paths'
import { progressFraction } from './ProgressStep'

export interface ImportItem {
  follow: Follow
  row: Import | undefined
}

export interface ImportActivity {
  items: ImportItem[]
  running: number
  finished: number
  failed: number
  /** Progress of the running imports together, when they say how far they are. */
  fraction: number | null
}

/**
 * The imports being followed, with where each one is. An import you have open
 * on screen is left out: the page already says it all.
 */
export function useImportActivity(): ImportActivity {
  const { pathname } = useLocation()
  const queryClient = useQueryClient()
  const follows = useFollowing().filter(
    (item) => !pathname.endsWith(importPaths.run(item.workspaceSlug, item.projectSlug, item.id)),
  )
  const results = useQueries({ queries: follows.map((item) => importQuery(queryClient, item.id)) })
  const items = follows.map<ImportItem>((item, index) => ({
    follow: item,
    row: results[index]?.data,
  }))

  // What is gone, was never started or ended some other way is not followed any more.
  const forgotten = items
    .filter(
      ({ row }, index) =>
        isApiError(results[index]?.error, 404) ||
        (row && ['analyzed', 'undone', 'cancelled'].includes(row.state)),
    )
    .map(({ follow }) => follow.id)
    .join(',')
  useEffect(() => {
    for (const id of forgotten ? forgotten.split(',') : []) unfollow(id)
  }, [forgotten])

  const running = items.filter(({ row }) => isRunning(row?.state) || !row)
  const fractions = running
    .map(({ row }) => progressFraction(row?.progress ?? null))
    .filter((value): value is number => value !== null)
  return {
    items,
    running: running.length,
    finished: items.filter(({ row }) => row?.state === 'done').length,
    failed: items.filter(({ row }) => row?.state === 'failed').length,
    fraction: fractions.length
      ? fractions.reduce((sum, value) => sum + value, 0) / fractions.length
      : null,
  }
}

/** The rows of the followed imports, in the dock under the uploads. */
export function ImportActivityRows({ items }: { items: ImportItem[] }) {
  const { t } = useTranslation('imports')
  if (items.length === 0) return null
  return (
    <div>
      <p className="px-2 pt-1.5 pb-1 text-xs font-semibold text-fg-subtle">{t('dock.label')}</p>
      <ul className="grid gap-px">
        {items.map((item) => (
          <ImportRow key={item.follow.id} item={item} />
        ))}
      </ul>
    </div>
  )
}

function ImportRow({ item: { follow, row } }: { item: ImportItem }) {
  const { t, i18n } = useTranslation('imports')
  const href = importPaths.run(follow.workspaceSlug, follow.projectSlug, follow.id)
  const running = !row || isRunning(row.state)
  const fraction = progressFraction(row?.progress ?? null)
  const step = row?.progress?.step
  const known = step && ['reading', 'pages', 'attachments', 'content'].includes(step)

  let status: string
  let tone: 'neutral' | 'success' | 'danger' = 'neutral'
  if (running) {
    status = known
      ? `${t(`progress.steps.${step as 'reading'}`)}${
          row?.progress && row.progress.total > 0
            ? ` · ${t('progress.count', {
                done: formatNumber(row.progress.done, i18n.language),
                total: formatNumber(row.progress.total, i18n.language),
              })}`
            : ''
        }`
      : t('progress.queued')
  } else if (row.state === 'done') {
    tone = 'success'
    const pages = row.report?.created.length ?? row.analysis?.pages
    status = pages === undefined ? t('state.done') : t('dock.pagesCreated', { count: pages })
  } else {
    tone = 'danger'
    status = t('state.failed')
  }

  return (
    <li className="flex gap-2.5 rounded-md px-2 py-1.5 transition-colors duration-(--duration-fast) ease-out hover:bg-glass-hover">
      <FileArchive aria-hidden className={cn(iconSm, 'mt-0.5 shrink-0 text-fg-subtle')} />
      <div className="grid min-w-0 flex-1 gap-1">
        <div>
          <p className="truncate text-sm font-medium" title={follow.fileName}>
            {t('dock.from', { source: t(`source.${follow.format}.name`) })}
          </p>
          <p
            className={cn(
              'flex items-center gap-1.5 text-xs',
              tone === 'success' && 'text-success-text',
              tone === 'danger' && 'text-danger-text',
              tone === 'neutral' && 'text-fg-muted',
            )}
          >
            {tone === 'success' ? <CircleCheck aria-hidden className={iconSm} /> : null}
            {tone === 'danger' ? <TriangleAlert aria-hidden className={iconSm} /> : null}
            <span className="min-w-0 truncate">{status}</span>
          </p>
        </div>
        {running ? (
          fraction === null ? (
            <Skeleton className="h-1 w-1/2" />
          ) : (
            <div
              role="progressbar"
              aria-label={follow.fileName}
              aria-valuemin={0}
              aria-valuemax={100}
              aria-valuenow={Math.round(fraction * 100)}
              className="h-1 overflow-hidden rounded-full bg-glass-active"
            >
              <div
                className="h-full rounded-full bg-secondary transition-[width] duration-(--duration-base) ease-out motion-reduce:transition-none"
                style={{ width: `${fraction * 100}%` }}
              />
            </div>
          )
        ) : null}
        <p className="sr-only">{t('dock.into', { project: follow.projectName })}</p>
      </div>
      <div className="flex shrink-0 items-start gap-1">
        <Button asChild size="xs" variant="ghost">
          <Link to={href}>{running ? t('dock.open') : t('dock.report')}</Link>
        </Button>
        {running ? null : (
          <IconButton
            label={t('dock.dismiss', { name: follow.fileName })}
            tooltip={false}
            size="xs"
            icon={<X aria-hidden className={iconSm} />}
            onClick={() => unfollow(follow.id)}
          />
        )}
      </div>
    </li>
  )
}
