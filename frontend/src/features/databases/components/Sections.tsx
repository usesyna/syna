import { RevealRowContext, useReportEmptyView, useReportRows } from '../row/navigation'
import { ChevronDown, ChevronRight, Plus } from 'lucide-react'
import { useCallback, useContext, useEffect, useRef, useState } from 'react'
import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { Button } from '@/components/ui/Button'
import { Skeleton } from '@/components/ui/Skeleton'
import { useRows } from '../api'
import { useDatabaseContext } from '../context'
import type { GroupKey, Property, QueryGroup, Row } from '../model/types'
import { orderGroups } from '../model/viewState'
import { useNewRow } from '../useNewRow'
import { useViewControls } from '../viewContext'
import { GroupLabel } from './GroupLabel'
import { groupRowWindows, RetryRows, ShowMoreRows, usePagedRows, useRowWindow } from './RowPaging'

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

interface SectionContent {
  render: (rows: Row[], key: string) => ReactNode
  skeleton: ReactNode
  /** The list uses view-wide paging and focuses a newly shown row. */
  focusRow?: (index: number) => void
}

/** The rows of a list or gallery, in one stream or split into groups. */
export function Sections(props: SectionContent) {
  const { database } = useDatabaseContext()
  const { spec } = useViewControls()
  const groupProp = spec.group_by
    ? database.properties.find((prop) => prop.id === spec.group_by)
    : undefined
  if (!groupProp) return <Stream {...props} />
  return <Grouped {...props} groupProp={groupProp} />
}

function Stream({ render, skeleton, focusRow }: SectionContent) {
  const { database, learnUsers } = useDatabaseContext()
  const { spec, config } = useViewControls()
  const revealRow = useContext(RevealRowContext)
  const { key, count, ensureVisible, showMore } = useRowWindow(database.id, spec, config.row_limit)
  const pageSize = (focusRow && config.row_limit) || PAGE
  const query = useRows(database.id, spec, { pageSize })
  const { rows, loaded } = usePagedRows(
    query,
    focusRow ? count : undefined,
    focusRow && revealRow?.seek ? revealRow.id : undefined,
  )
  const revealIndex =
    focusRow && revealRow ? loaded.findIndex((row) => row.id === revealRow.id) : -1
  useEffect(() => {
    if (revealIndex >= 0 && !query.isPlaceholderData) ensureVisible(revealIndex + 1)
  }, [ensureVisible, revealIndex, query.isPlaceholderData])
  useReportRows(rows, query.isError ? null : { spec, pageSize }, 0, !query.isPlaceholderData)
  useEffect(() => {
    const users = query.data?.pages.flatMap((page) => page.users) ?? []
    if (users.length) learnUsers(users)
  }, [query.data, learnUsers])
  const sentinel = useLoadMore(
    () => {
      if (query.hasNextPage && !query.isFetchingNextPage) void query.fetchNextPage()
    },
    !focusRow && Boolean(query.hasNextPage),
  )
  if (query.isPending) return <>{skeleton}</>
  if (!rows.length) return query.isError ? <RetryRows query={query} /> : <EmptySections />
  const total = query.hasNextPage ? query.data?.pages[0]?.total : loaded.length
  return (
    <>
      {render(rows, 'all')}
      {focusRow ? (
        <>
          {config.row_limit !== null ? (
            <ShowMoreRows
              key={key}
              shown={rows.length}
              total={total ?? (query.hasNextPage ? undefined : rows.length)}
              loading={rows.length < Math.min(count, total ?? count) && query.hasNextPage}
              onShowMore={showMore}
              focusRow={focusRow}
            />
          ) : null}
          <RetryRows query={query} />
        </>
      ) : (
        <div ref={sentinel} aria-hidden className="h-px" />
      )}
      {query.isFetchingNextPage ? <div className="px-4 py-3 sm:px-0">{skeleton}</div> : null}
    </>
  )
}

function EmptySections() {
  const { t } = useTranslation('databases')
  const { spec } = useViewControls()
  return (
    <p className="px-4 py-8 text-sm text-fg-subtle sm:px-0">
      {spec.filter || spec.search ? t('empty.filtered') : t('empty.cards')}
    </p>
  )
}

function Grouped({
  groupProp,
  render,
  skeleton,
  focusRow,
}: SectionContent & { groupProp: Property }) {
  const { database } = useDatabaseContext()
  const { spec, config } = useViewControls()
  const [collapsed, setCollapsed] = useState<Set<GroupKey>>(() => new Set())
  const [loadedCounts, setLoadedCounts] = useState<Map<GroupKey, number>>(() => new Map())
  const { key, count, ensureVisible, showMore } = useRowWindow(database.id, spec, config.row_limit)
  const groupsQuery = useRows(database.id, spec, { pageSize: 1 })
  const groups = orderGroups(groupsQuery.data?.pages[0]?.groups ?? [], config).filter(
    (group) => !group.hidden,
  )
  const { sections, total } = groupRowWindows(groups, collapsed, count)
  const shown = sections.reduce(
    (sum, section) => sum + Math.min(section.count, loadedCounts.get(section.group.key) ?? 0),
    0,
  )
  const reportCount = useCallback((key: GroupKey, rows: number) => {
    setLoadedCounts((current) =>
      current.get(key) === rows ? current : new Map(current).set(key, rows),
    )
  }, [])
  useReportEmptyView(
    !groupsQuery.isPending &&
      !groupsQuery.isPlaceholderData &&
      (groupsQuery.isError || groups.every((group) => collapsed.has(group.key))),
  )
  if (groupsQuery.isPending) return <>{skeleton}</>
  if (!groups.length)
    return groupsQuery.isError ? <RetryRows query={groupsQuery} /> : <EmptySections />
  return (
    <>
      <div className="grid gap-6">
        {sections.map(({ group, count: limit, offset }, index) => (
          <Section
            key={String(group.key)}
            groupProp={groupProp}
            group={group}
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
            render={render}
            skeleton={skeleton}
            limit={focusRow ? limit : undefined}
            offset={offset}
            ensureVisible={ensureVisible}
            reportCount={focusRow && config.row_limit !== null ? reportCount : undefined}
          />
        ))}
      </div>
      {focusRow && config.row_limit !== null ? (
        <ShowMoreRows
          key={key}
          shown={shown}
          total={total}
          loading={shown < Math.min(count, total)}
          onShowMore={showMore}
          focusRow={focusRow}
        />
      ) : null}
    </>
  )
}

function Section({
  groupProp,
  group,
  open,
  toggle,
  order,
  render,
  skeleton,
  limit,
  offset,
  ensureVisible,
  reportCount,
}: SectionContent & {
  groupProp: Property
  group: QueryGroup
  open: boolean
  toggle: () => void
  order: number
  limit: number | undefined
  offset: number
  ensureVisible: (end: number) => void
  reportCount?: (key: GroupKey, count: number) => void
}) {
  const { t } = useTranslation('databases')
  const { key: groupKey, count } = group
  const { database, canEdit, learnUsers } = useDatabaseContext()
  const { spec, config } = useViewControls()
  const newRow = useNewRow()
  const reveal = useContext(RevealRowContext)
  const pageSize = (limit !== undefined && config.row_limit) || 30
  const query = useRows(database.id, spec, {
    group: groupKey,
    pageSize,
    enabled: open && limit !== 0,
  })
  const { rows, loaded } = usePagedRows(query, limit)
  const revealIndex =
    reveal && limit !== undefined ? loaded.findIndex((row) => row.id === reveal.id) : -1
  useEffect(() => {
    if (open && revealIndex >= 0 && !query.isPlaceholderData)
      ensureVisible(offset + revealIndex + 1)
  }, [ensureVisible, offset, open, query.isPlaceholderData, revealIndex])
  useEffect(() => {
    reportCount?.(groupKey, rows.length)
    return () => reportCount?.(groupKey, 0)
  }, [reportCount, groupKey, rows.length])
  useReportRows(
    rows,
    query.isError ? null : { spec, group: groupKey, pageSize },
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
          <GroupLabel prop={groupProp} group={group} />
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
          {limit !== 0 && (query.isPending ? skeleton : render(rows, String(groupKey)))}
          {limit !== undefined && limit > 0 ? <RetryRows query={query} /> : null}
          {limit === undefined && query.hasNextPage ? (
            <Button
              size="sm"
              variant="ghost"
              className="mt-2 ml-4 sm:ml-0"
              loading={query.isFetchingNextPage}
              onClick={() => void query.fetchNextPage()}
            >
              {t('rows.loadMore', { count: Math.min(pageSize, count - rows.length) })}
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
