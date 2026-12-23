import { useEffect, useMemo } from 'react'
import { flattenRows, useRows } from '../api'
import { useDatabaseContext } from '../context'
import type { FilterNode, Property } from '../model/types'
import { useReportRows } from '../row/navigation'
import { useViewControls } from '../viewContext'

// A map holds every row with a place; past this many it says so.
export const MAP_LIMIT = 2000

/** The rows with a place, on top of the filter and the search of the view. */
export function useMapRows(place: Property | undefined) {
  const { database, learnUsers } = useDatabaseContext()
  const { spec } = useViewControls()
  const mapSpec = useMemo(() => {
    if (!place) return spec
    const filled: FilterNode = { property: place.id, operator: 'is_not_empty' }
    return {
      ...spec,
      group_by: null,
      filter: spec.filter ? { and: [spec.filter, filled] } : { and: [filled] },
    }
  }, [spec, place])
  const query = useRows(database.id, mapSpec, { pageSize: 200, enabled: Boolean(place) })
  const rows = useMemo(() => flattenRows(query.data), [query.data])
  useReportRows(
    rows,
    place && !query.isError ? { spec: mapSpec, pageSize: 200 } : null,
    0,
    !place || !query.isPlaceholderData,
  )
  const total = query.data?.pages[0]?.total ?? 0
  useEffect(() => {
    if (query.hasNextPage && !query.isFetchingNextPage && rows.length < MAP_LIMIT)
      void query.fetchNextPage()
  }, [query, rows.length])
  useEffect(() => {
    const users = query.data?.pages.flatMap((page) => page.users) ?? []
    if (users.length) learnUsers(users)
  }, [query.data, learnUsers])
  return {
    rows,
    loading: query.isPending,
    truncated: total > rows.length && rows.length >= MAP_LIMIT,
  }
}
