import { useReportRows } from '../row/navigation'
import { useEffect, useMemo } from 'react'
import { flattenRows, useRows } from '../api'
import { useDatabaseContext } from '../context'
import { toIsoDay } from '../model/dates'
import type { FilterNode, Property, Row } from '../model/types'
import { useViewControls } from '../viewContext'

// A calendar or a timeline holds every row of its range; past this many it says so.
export const RANGE_LIMIT = 2000

/**
 * The rows whose date overlaps a range of days, on top of the view's own
 * filter and search, loaded page after page until the range is complete.
 */
export function useRangeRows(dateProp: Property | undefined, from: Date, to: Date) {
  const { database, learnUsers } = useDatabaseContext()
  const { spec } = useViewControls()
  const first = toIsoDay(from)
  const last = toIsoDay(to)
  const rangeSpec = useMemo(() => {
    if (!dateProp) return spec
    const overlap: FilterNode = {
      property: dateProp.id,
      operator: 'overlaps',
      value: [first, last],
    }
    return {
      ...spec,
      group_by: null,
      filter: spec.filter ? { and: [spec.filter, overlap] } : { and: [overlap] },
      sorts: [{ property: dateProp.id, direction: 'ascending' as const }],
    }
  }, [spec, dateProp, first, last])
  const query = useRows(database.id, rangeSpec, { pageSize: 200, enabled: Boolean(dateProp) })
  const rows: Row[] = useMemo(() => flattenRows(query.data), [query.data])
  useReportRows(
    rows,
    dateProp && !query.isError ? { spec: rangeSpec, pageSize: 200 } : null,
    0,
    !dateProp || !query.isPlaceholderData,
  )
  const total = query.data?.pages[0]?.total ?? 0
  useEffect(() => {
    if (query.hasNextPage && !query.isFetchingNextPage && rows.length < RANGE_LIMIT) {
      void query.fetchNextPage()
    }
  }, [query, rows.length])
  useEffect(() => {
    const users = query.data?.pages.flatMap((page) => page.users) ?? []
    if (users.length) learnUsers(users)
  }, [query.data, learnUsers])
  return {
    rows,
    total,
    loading: query.isPending,
    truncated: total > rows.length && rows.length >= RANGE_LIMIT,
    spec: rangeSpec,
  }
}

/** The date property a calendar or timeline shows, and whether people can move its dates. */
export function useDateProperty(): { prop: Property | undefined; movable: boolean } {
  const { database, canEdit } = useDatabaseContext()
  const { config } = useViewControls()
  const prop =
    database.properties.find((item) => item.id === config.date_property) ??
    database.properties.find((item) => item.type === 'date')
  return { prop, movable: canEdit && prop?.type === 'date' }
}
