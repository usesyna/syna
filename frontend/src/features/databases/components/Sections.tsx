import { useReportEmptyView, useReportRows } from '../row/navigation'
import { ChevronDown, ChevronRight, Plus } from 'lucide-react'
import { useEffect, useMemo, useRef, useState } from 'react'
import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { Button } from '@/components/ui/Button'
import { Skeleton } from '@/components/ui/Skeleton'
import { flattenRows, useRows } from '../api'
import { useDatabaseContext } from '../context'
import type { GroupKey, Property, Row } from '../model/types'
import { orderGroups } from '../model/viewState'
import { useNewRow } from '../useNewRow'
import { useViewControls } from '../viewContext'
import { GroupLabel } from './GroupLabel'

const PAGE = 60

/** Loads the next page when an element scrolls into view. */
export function useLoadMore(onVisible: () => void, enabled: boolean) {
  const ref = useRef<HTMLDivElement>(null)
  const callback = useRef(onVisible)
  useEffect(() => {
    callback.current = onVisible
  }, [onVisible])
  useEffect(() => {
    const element = ref.current
    if (!element || !enabled) return
    const observer = new IntersectionObserver(
      (entries) => {
        if (entries.some((entry) => entry.isIntersecting)) callback.current()
      },
      { rootMargin: '600px' },
    )
    observer.observe(element)
    return () => observer.disconnect()
  }, [enabled])
  return ref
}

/**
 * The rows of a view for the list and gallery layouts: one stream, or a
 * section per group with its own count and paging.
 */
export function Sections({
  render,
  skeleton,
}: {
  render: (rows: Row[], key: string) => ReactNode
  skeleton: ReactNode
}) {
  const { database } = useDatabaseContext()
  const { spec, config } = useViewControls()
  const groupProp = spec.group_by
    ? database.properties.find((prop) => prop.id === spec.group_by)
    : undefined
  if (!groupProp) return <Stream render={render} skeleton={skeleton} />
  return (
    <Grouped
      groupProp={groupProp}
      render={render}
      skeleton={skeleton}
      hideEmpty={config.hide_empty_groups}
    />
  )
}

function Stream({
  render,
  skeleton,
}: {
  render: (rows: Row[], key: string) => ReactNode
  skeleton: ReactNode
}) {
  const { t } = useTranslation('databases')
  const { database, learnUsers } = useDatabaseContext()
  const { spec } = useViewControls()
  const query = useRows(database.id, spec, { pageSize: PAGE })
  const rows = useMemo(() => flattenRows(query.data), [query.data])
  useReportRows(rows, query.isError ? null : { spec, pageSize: PAGE }, 0, !query.isPlaceholderData)
  useEffect(() => {
    const users = query.data?.pages.flatMap((page) => page.users) ?? []
    if (users.length) learnUsers(users)
  }, [query.data, learnUsers])
  const sentinel = useLoadMore(() => {
    if (query.hasNextPage && !query.isFetchingNextPage) void query.fetchNextPage()
  }, Boolean(query.hasNextPage))
  if (query.isPending) return <>{skeleton}</>
  if (!rows.length) {
    return (
      <p className="px-4 py-8 text-sm text-fg-subtle sm:px-0">
        {spec.filter || spec.search ? t('empty.filtered') : t('empty.cards')}
      </p>
    )
  }
  return (
    <>
      {render(rows, 'all')}
      <div ref={sentinel} aria-hidden className="h-px" />
      {query.isFetchingNextPage ? <div className="px-4 py-3 sm:px-0">{skeleton}</div> : null}
    </>
  )
}

function Grouped({
  groupProp,
  render,
  skeleton,
  hideEmpty,
}: {
  groupProp: Property
  render: (rows: Row[], key: string) => ReactNode
  skeleton: ReactNode
  hideEmpty: boolean
}) {
  const { database } = useDatabaseContext()
  const { spec, config } = useViewControls()
  const [collapsed, setCollapsed] = useState<Set<GroupKey>>(() => new Set())
  const groupsQuery = useRows(database.id, spec, { pageSize: 1 })
  const groups = orderGroups(groupsQuery.data?.pages[0]?.groups ?? [], config).filter(
    (group) =>
      !group.hidden &&
      !(hideEmpty && group.count === 0) &&
      !(group.key === null && group.count === 0),
  )
  useReportEmptyView(
    !groupsQuery.isPending &&
      !groupsQuery.isPlaceholderData &&
      (groupsQuery.isError || groups.every((group) => collapsed.has(group.key))),
  )
  if (groupsQuery.isPending) return <>{skeleton}</>
  return (
    <div className="grid gap-6">
      {groups.map((group, index) => (
        <Section
          key={String(group.key)}
          groupProp={groupProp}
          groupKey={group.key}
          order={index}
          open={!collapsed.has(group.key)}
          toggle={() =>
            setCollapsed((current) => {
              const next = new Set(current)
              if (next.has(group.key)) next.delete(group.key)
              else next.add(group.key)
              return next
            })
          }
          count={group.count}
          render={render}
          skeleton={skeleton}
        />
      ))}
    </div>
  )
}

function Section({
  groupProp,
  groupKey,
  open,
  toggle,
  order,
  count,
  render,
  skeleton,
}: {
  groupProp: Property
  groupKey: GroupKey
  open: boolean
  toggle: () => void
  order: number
  count: number
  render: (rows: Row[], key: string) => ReactNode
  skeleton: ReactNode
}) {
  const { t } = useTranslation('databases')
  const { database, canEdit, learnUsers } = useDatabaseContext()
  const { spec } = useViewControls()
  const newRow = useNewRow()
  const query = useRows(database.id, spec, { group: groupKey, pageSize: 30, enabled: open })
  const rows = useMemo(() => flattenRows(query.data), [query.data])
  useReportRows(
    rows,
    query.isError ? null : { spec, group: groupKey, pageSize: 30 },
    order,
    open && !query.isPlaceholderData,
  )
  useEffect(() => {
    const users = query.data?.pages.flatMap((page) => page.users) ?? []
    if (users.length) learnUsers(users)
  }, [query.data, learnUsers])
  const Chevron = open ? ChevronDown : ChevronRight
  const value =
    groupKey === null
      ? undefined
      : groupProp.type === 'select' || groupProp.type === 'status'
        ? groupKey
        : [groupKey]
  return (
    <section aria-label={String(count)}>
      <div className="mb-2 flex items-center gap-1 px-4 sm:px-0">
        <button
          type="button"
          aria-expanded={open}
          onClick={toggle}
          className="flex h-7 cursor-pointer items-center gap-1.5 rounded-sm pr-2 pl-1 text-sm font-semibold hover:bg-muted"
        >
          <Chevron aria-hidden className="size-3.5 text-fg-subtle" />
          <GroupLabel prop={groupProp} groupKey={groupKey} />
          <span className="text-xs font-medium text-fg-subtle tabular-nums">{count}</span>
        </button>
        {canEdit ? (
          <button
            type="button"
            aria-label={t('rows.newIn')}
            onClick={() =>
              void newRow({ values: value === undefined ? {} : { [groupProp.id]: value } })
            }
            className="grid size-6 cursor-pointer place-items-center rounded-sm text-fg-subtle hover:bg-muted hover:text-fg"
          >
            <Plus aria-hidden className="size-3.5" />
          </button>
        ) : null}
      </div>
      {open ? (
        <>
          {query.isPending ? skeleton : render(rows, String(groupKey))}
          {query.hasNextPage ? (
            <Button
              size="sm"
              variant="ghost"
              className="mt-2 ml-4 sm:ml-0"
              loading={query.isFetchingNextPage}
              onClick={() => void query.fetchNextPage()}
            >
              {t('rows.loadMore', { count: Math.min(30, count - rows.length) })}
            </Button>
          ) : null}
        </>
      ) : null}
    </section>
  )
}

export function ListSkeleton() {
  const { t } = useTranslation('databases')
  return (
    <div aria-busy className="grid gap-4 px-4 py-3 sm:px-0">
      <span className="sr-only">{t('rows.loading')}</span>
      {Array.from({ length: 6 }, (_, index) => (
        <Skeleton key={index} style={{ width: `${60 - index * 5}%` }} />
      ))}
    </div>
  )
}
