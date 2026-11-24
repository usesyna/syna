import { RevealRowContext, useReportEmptyView, useReportRows } from '../row/navigation'
import { ChevronDown, ChevronRight, Plus } from 'lucide-react'
import { useCallback, useContext, useEffect, useMemo, useRef, useState } from 'react'
import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { Skeleton } from '@/components/ui/Skeleton'
import { useRows } from '../api'
import { useDatabaseContext } from '../context'
import type { GroupKey, Property, QueryGroup, Row } from '../model/types'
import { orderGroups } from '../model/viewState'
import { useNewRow } from '../useNewRow'
import { useViewControls } from '../viewContext'
import { GroupLabel } from './GroupLabel'
import {
  LoadMoreGroupRows,
  RetryRows,
  ShowMoreRows,
  useGroupRows,
  useLoadMoreRows,
  usePagedRows,
  useRowWindow,
} from './RowPaging'

const PAGE = 60

type FocusRow = (index: number) => void
type RegisterFocus = (focus: FocusRow) => () => void

interface SectionContent {
  render: (rows: Row[], key: string, registerFocus: RegisterFocus, order: number) => ReactNode
  skeleton: ReactNode
  list?: boolean
}

function useRowFocus() {
  const focus = useRef<FocusRow | null>(null)
  const registerFocus = useCallback<RegisterFocus>((callback) => {
    focus.current = callback
    return () => {
      focus.current = null
    }
  }, [])
  const focusRow = useCallback<FocusRow>((index) => focus.current?.(index), [])
  return { focusRow, registerFocus }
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

function Stream({ render, skeleton, list }: SectionContent) {
  const { database, learnUsers } = useDatabaseContext()
  const { spec, config } = useViewControls()
  const revealRow = useContext(RevealRowContext)
  const { focusRow, registerFocus } = useRowFocus()
  const { key, count, ensureVisible, showMore } = useRowWindow(
    database.id,
    spec,
    list ? config.row_limit : null,
  )
  const pageSize = (list && config.row_limit) || PAGE
  const query = useRows(database.id, spec, { pageSize })
  const { rows, loaded, total } = usePagedRows(
    query,
    count,
    list && revealRow?.seek ? revealRow.id : undefined,
  )
  const revealIndex = list && revealRow ? loaded.findIndex((row) => row.id === revealRow.id) : -1
  useEffect(() => {
    if (revealIndex >= 0 && !query.isPlaceholderData) ensureVisible(revealIndex + 1)
  }, [ensureVisible, revealIndex, query.isPlaceholderData])
  useReportRows(rows, query.isError ? null : { spec, pageSize }, 0, !query.isPlaceholderData)
  useEffect(() => {
    const users = query.data?.pages.flatMap((page) => page.users) ?? []
    if (users.length) learnUsers(users)
  }, [query.data, learnUsers])
  const sentinel = useLoadMoreRows(query, count === undefined, list ? '0px' : '600px')
  if (query.isPending) return <>{skeleton}</>
  if (!rows.length) return query.isError ? <RetryRows query={query} /> : <EmptySections />
  return (
    <>
      {render(rows, 'all', registerFocus, 0)}
      {count === undefined ? (
        <>
          <div ref={sentinel} aria-hidden className="h-px" />
          <RetryRows query={query} />
        </>
      ) : (
        <ShowMoreRows
          key={key}
          query={query}
          shown={rows.length}
          total={total}
          count={count}
          onShowMore={showMore}
          focusRow={focusRow}
        />
      )}
      {query.isFetchingNextPage && count === undefined ? (
        <div className="px-4 py-3 sm:px-0">{skeleton}</div>
      ) : null}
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

function Grouped({ groupProp, render, skeleton, list }: SectionContent & { groupProp: Property }) {
  const { database } = useDatabaseContext()
  const { spec, config } = useViewControls()
  const [collapsed, setCollapsed] = useState<Set<GroupKey>>(() => new Set())
  const groupsQuery = useRows(database.id, spec, { pageSize: 1 })
  const groups = useMemo(
    () =>
      orderGroups(groupsQuery.data?.pages[0]?.groups ?? [], config).filter(
        (group) => !group.hidden,
      ),
    [groupsQuery.data, config],
  )
  useReportEmptyView(
    !groupsQuery.isPending &&
      !groupsQuery.isPlaceholderData &&
      (groupsQuery.isError || groups.every((group) => !group.count || collapsed.has(group.key))),
  )
  if (groupsQuery.isPending) return <>{skeleton}</>
  if (!groups.length)
    return groupsQuery.isError ? <RetryRows query={groupsQuery} /> : <EmptySections />
  return (
    <>
      <div className="grid gap-6">
        {groups.map((group, index) => (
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
            list={list}
          />
        ))}
      </div>
      <RetryRows query={groupsQuery} />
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
  list,
}: SectionContent & {
  groupProp: Property
  group: QueryGroup
  open: boolean
  toggle: () => void
  order: number
}) {
  const { t } = useTranslation('databases')
  const { key: groupKey, count } = group
  const { database, canEdit, learnUsers } = useDatabaseContext()
  const { spec, config } = useViewControls()
  const newRow = useNewRow()
  const reveal = useContext(RevealRowContext)
  const { focusRow, registerFocus } = useRowFocus()
  const {
    key,
    count: limit,
    ensureVisible,
    showMore,
  } = useRowWindow(database.id, spec, list ? config.row_limit : null, groupKey)
  const pageSize = (list && config.row_limit) || 30
  const { groupRef, query } = useGroupRows<HTMLElement>(
    database.id,
    spec,
    groupKey,
    pageSize,
    open && count > 0,
    list ?? false,
  )
  const { rows, loaded, total } = usePagedRows(query, limit)
  const revealIndex = reveal && list ? loaded.findIndex((row) => row.id === reveal.id) : -1
  useEffect(() => {
    if (open && revealIndex >= 0 && !query.isPlaceholderData) ensureVisible(revealIndex + 1)
  }, [ensureVisible, open, query.isPlaceholderData, revealIndex])
  useReportRows(
    rows,
    query.isError ? null : { spec, group: groupKey, pageSize },
    order,
    open && count > 0 && !query.isPlaceholderData,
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
    <section ref={groupRef} aria-label={String(count)}>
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
      {open && count > 0 ? (
        <>
          {query.isPending ? skeleton : render(rows, String(groupKey), registerFocus, order)}
          {limit === undefined ? (
            <LoadMoreGroupRows
              query={query}
              pageSize={pageSize}
              shown={rows.length}
              total={count}
            />
          ) : (
            <ShowMoreRows
              key={key}
              query={query}
              shown={rows.length}
              total={total}
              count={limit}
              onShowMore={showMore}
              focusRow={focusRow}
            />
          )}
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
