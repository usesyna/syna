import { hashKey } from '@tanstack/react-query'
import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Button } from '@/components/ui/Button'
import type { useRows } from '../api'
import { flattenRows } from '../api'
import type { GroupKey, QueryGroup, RowLimit } from '../model/types'
import type { QuerySpec } from '../model/viewState'

/** Keep the visible row count local to the surface, even when it shares cached pages. */
export function useRowWindow(databaseId: string, spec: QuerySpec, limit: RowLimit) {
  const key = hashKey([databaseId, spec, limit])
  const initial = limit ?? Infinity
  const [window, setWindow] = useState({ key, count: initial })
  if (window.key !== key) setWindow({ key, count: initial })
  const count = window.key === key ? window.count : initial
  const ensureVisible = useCallback(
    (end: number) => {
      if (limit === null) return
      setWindow((current) => {
        if (current.key !== key || end <= current.count) return current
        return { key, count: Math.ceil(end / limit) * limit }
      })
    },
    [key, limit],
  )
  return { key, count, ensureVisible, showMore: () => ensureVisible(count + (limit ?? 0)) }
}

/** Allocate the view's row count in display order, skipping collapsed groups. */
export function groupRowWindows(
  groups: QueryGroup[],
  collapsed: ReadonlySet<GroupKey>,
  count: number,
) {
  let total = 0
  const sections = groups.map((group) => {
    const offset = total
    const size = collapsed.has(group.key) ? 0 : group.count
    total += size
    const visible =
      count === Infinity && size > 0 ? Infinity : Math.min(size, Math.max(0, count - offset))
    return { group, offset, count: visible }
  })
  return { sections, total }
}

type RowsQuery = ReturnType<typeof useRows>

export function usePagedRows(query: RowsQuery, count: number | undefined, seekId?: string) {
  const loaded = useMemo(() => flattenRows(query.data), [query.data])
  const seekIndex = seekId === undefined ? -1 : loaded.findIndex((row) => row.id === seekId)
  const needsPage =
    (count !== undefined && loaded.length < count) || (seekId !== undefined && seekIndex < 0)
  const { fetchNextPage, hasNextPage, isError, isFetching, isPlaceholderData } = query
  useEffect(() => {
    if (needsPage && hasNextPage && !isFetching && !isError && !isPlaceholderData) {
      void fetchNextPage({ cancelRefetch: false })
    }
  }, [needsPage, loaded.length, fetchNextPage, hasNextPage, isFetching, isError, isPlaceholderData])
  const rows = useMemo(
    () => (count === undefined || count >= loaded.length ? loaded : loaded.slice(0, count)),
    [count, loaded],
  )
  return { rows, loaded }
}

/** Keep the action focused during loading, then move into the new rows. */
export function ShowMoreRows({
  shown,
  total,
  loading,
  onShowMore,
  focusRow,
}: {
  shown: number
  total: number | undefined
  loading: boolean
  onShowMore: () => void
  focusRow: (index: number) => void
}) {
  const { t } = useTranslation('databases')
  const button = useRef<HTMLButtonElement>(null)
  const firstNew = useRef<number | null>(null)
  const remaining = total === undefined ? undefined : Math.max(0, total - shown)
  useLayoutEffect(() => {
    const index = firstNew.current
    if (index === null || loading) return
    if (shown <= index && remaining !== 0) return
    firstNew.current = null
    if (
      document.activeElement === button.current ||
      (!button.current && document.activeElement === document.body)
    ) {
      if (shown > index) focusRow(index)
      else if (shown > 0) focusRow(shown - 1)
    }
  }, [shown, loading, remaining, focusRow])

  if (remaining === 0) return null
  return (
    <Button
      ref={button}
      size="sm"
      variant="ghost"
      className="sticky left-0 mt-2 ml-2"
      loading={loading}
      onClick={(event) => {
        event.currentTarget.focus({ preventScroll: true })
        firstNew.current = shown
        onShowMore()
      }}
    >
      {remaining === undefined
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
      onClick={() =>
        void (query.isFetchNextPageError
          ? query.fetchNextPage({ cancelRefetch: false })
          : query.refetch())
      }
    >
      {t('rows.retry')}
    </Button>
  )
}
