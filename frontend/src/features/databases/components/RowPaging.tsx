import { hashKey } from '@tanstack/react-query'
import {
  useCallback,
  useEffect,
  useEffectEvent,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
} from 'react'
import { useTranslation } from 'react-i18next'
import { Button } from '@/components/ui/Button'
import { flattenRows, useRows } from '../api'
import type { GroupKey, RowLimit } from '../model/types'
import type { QuerySpec } from '../model/viewState'

/** Keep each stream's visible row count local, even when it shares cached pages. */
export function useRowWindow(
  databaseId: string,
  spec: QuerySpec,
  limit: RowLimit,
  group?: GroupKey,
) {
  const key = hashKey([databaseId, spec, limit, group])
  const initial = limit ?? undefined
  const [window, setWindow] = useState<{ key: string; count: number | undefined }>({
    key,
    count: initial,
  })
  if (window.key !== key) setWindow({ key, count: initial })
  const count = window.key === key ? window.count : initial
  const ensureVisible = useCallback(
    (end: number) => {
      if (limit === null) return
      setWindow((current) => {
        if (current.key !== key || current.count === undefined || end <= current.count)
          return current
        return { key, count: Math.ceil(end / limit) * limit }
      })
    },
    [key, limit],
  )
  return { key, count, ensureVisible, showMore: () => ensureVisible((count ?? 0) + (limit ?? 0)) }
}

type RowsQuery = ReturnType<typeof useRows>

export function usePagedRows(query: RowsQuery, count?: number, seekId?: string) {
  const loaded = useMemo(() => flattenRows(query.data), [query.data])
  const needsPage =
    (count !== undefined && loaded.length < count) ||
    (seekId !== undefined && !loaded.some((row) => row.id === seekId))
  const { fetchNextPage, hasNextPage, isEnabled, isError, isFetching, isPlaceholderData } = query
  useEffect(() => {
    if (needsPage && hasNextPage && isEnabled && !isFetching && !isError && !isPlaceholderData) {
      void fetchNextPage({ cancelRefetch: false })
    }
  }, [
    needsPage,
    loaded.length,
    fetchNextPage,
    hasNextPage,
    isEnabled,
    isFetching,
    isError,
    isPlaceholderData,
  ])
  const rows = useMemo(
    () => (count === undefined || count >= loaded.length ? loaded : loaded.slice(0, count)),
    [count, loaded],
  )
  const total = hasNextPage ? (query.data?.pages[0]?.total ?? undefined) : loaded.length
  return { rows, loaded, total }
}

/** Delay expanded groups' row requests until the group nears the viewport. */
export function useGroupRows<T extends HTMLElement>(
  databaseId: string,
  spec: QuerySpec,
  group: GroupKey,
  pageSize: number,
  open: boolean,
  lazy = true,
) {
  const groupRef = useRef<T>(null)
  const [near, setNear] = useState(() => typeof IntersectionObserver === 'undefined')
  useEffect(() => {
    const element = groupRef.current
    if (!element || !open || !lazy || typeof IntersectionObserver === 'undefined') return
    const observer = new IntersectionObserver(
      ([entry]) => {
        if (entry) setNear(entry.isIntersecting)
      },
      { rootMargin: '300px 0px' },
    )
    observer.observe(element)
    return () => observer.disconnect()
  }, [open, lazy])
  const query = useRows(databaseId, spec, { group, pageSize, enabled: open && (!lazy || near) })
  return { groupRef, query }
}

/** Observe the end of an unlimited stream through its enclosing scroll containers. */
export function useLoadMoreRows(query: RowsQuery, enabled: boolean, rootMargin = '0px') {
  const ref = useRef<HTMLDivElement>(null)
  const load = useEffectEvent(() => {
    if (query.hasNextPage && !query.isFetching && !query.isError && !query.isPlaceholderData) {
      void query.fetchNextPage({ cancelRefetch: false })
    }
  })
  const ready =
    enabled && query.hasNextPage && !query.isFetching && !query.isError && !query.isPlaceholderData
  useEffect(() => {
    const element = ref.current
    if (!element || !ready || typeof IntersectionObserver === 'undefined') return
    const observer = new IntersectionObserver(
      (entries) => {
        if (entries.some((entry) => entry.isIntersecting)) load()
      },
      { rootMargin },
    )
    observer.observe(element)
    return () => observer.disconnect()
  }, [ready, query.data, rootMargin])
  return ref
}

function retryRows(query: RowsQuery) {
  return query.isFetchNextPageError
    ? query.fetchNextPage({ cancelRefetch: false })
    : query.refetch()
}

/** Keep the action focused through loading and errors, then move into the new rows. */
export function ShowMoreRows({
  query,
  shown,
  total,
  count,
  onShowMore,
  focusRow,
}: {
  query: RowsQuery
  shown: number
  total: number | undefined
  count: number
  onShowMore: () => void
  focusRow: (index: number) => void
}) {
  const { t } = useTranslation('databases')
  const button = useRef<HTMLButtonElement>(null)
  const firstNew = useRef<number | null>(null)
  const remaining = total === undefined ? undefined : Math.max(0, total - shown)
  const loading = !query.isError && query.hasNextPage && shown < Math.min(count, total ?? count)
  const retry = query.isError
  useLayoutEffect(() => {
    const index = firstNew.current
    if (index === null || loading || retry) return
    if (shown <= index && remaining !== 0) return
    firstNew.current = null
    if (
      document.activeElement === button.current ||
      (!button.current && document.activeElement === document.body)
    ) {
      if (shown > index) focusRow(index)
      else if (shown > 0) focusRow(shown - 1)
    }
  }, [shown, loading, retry, remaining, focusRow])

  if (remaining === 0 && !retry) return null
  return (
    <Button
      ref={button}
      size="sm"
      variant="ghost"
      className="sticky left-0 mt-2 ml-2"
      loading={loading || (retry && query.isFetching)}
      onClick={(event) => {
        event.currentTarget.focus({ preventScroll: true })
        firstNew.current ??= shown
        if (retry) void retryRows(query)
        else onShowMore()
      }}
    >
      {retry
        ? t('rows.retry')
        : remaining === undefined
          ? t('rows.showMore')
          : t('rows.showMoreRemaining', { count: remaining })}
    </Button>
  )
}

export function RetryRows({ query }: { query: RowsQuery }) {
  const { t } = useTranslation('databases')
  if (!query.isError) return null
  return (
    <Button
      size="sm"
      variant="ghost"
      className="sticky left-0 mt-2 ml-2"
      loading={query.isFetching}
      onClick={() => void retryRows(query)}
    >
      {t('rows.retry')}
    </Button>
  )
}

export function LoadMoreGroupRows({
  query,
  pageSize,
  shown,
  total,
}: {
  query: RowsQuery
  pageSize: number
  shown: number
  total: number
}) {
  const { t } = useTranslation('databases')
  if (query.isError) return <RetryRows query={query} />
  if (!query.hasNextPage) return null
  return (
    <Button
      size="sm"
      variant="ghost"
      className="sticky left-0 mt-2 ml-2"
      loading={query.isFetchingNextPage}
      onClick={() => void query.fetchNextPage({ cancelRefetch: false })}
    >
      {t('rows.loadMore', { count: Math.min(pageSize, Math.max(1, total - shown)) })}
    </Button>
  )
}
