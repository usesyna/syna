import { hashKey, useQueries, useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'

export const pageSize = 50

interface FeedPage {
  revision: string
  next_cursor?: string | null
}

/** Refresh the first page and load older cursors on demand within that revision. */
export function usePagedFeed<T extends FeedPage>(
  key: readonly unknown[],
  fetchPage: (cursor: string | undefined, signal?: AbortSignal) => Promise<T>,
  {
    enabled = true,
    refetchInterval = 60_000,
    refetchOnWindowFocus = false,
  }: { enabled?: boolean; refetchInterval?: number | false; refetchOnWindowFocus?: boolean } = {},
) {
  const client = useQueryClient()
  const firstKey = [...key, 0]
  const first = useQuery({
    queryKey: firstKey,
    queryFn: () => fetchPage(undefined),
    enabled,
    refetchInterval,
    refetchOnWindowFocus,
  })
  const start = hashKey([...key, enabled ? first.data?.revision : undefined])
  const [older, setOlder] = useState<{ start: string; cursors: string[] }>({ start, cursors: [] })
  const cursors = older.start === start ? older.cursors : []
  if (older.start !== start) setOlder({ start, cursors: [] })
  const rest = useQueries({
    queries: cursors.map((cursor) => ({
      queryKey: [...key, start, cursor],
      queryFn: async ({ signal }: { signal: AbortSignal }) => {
        const page = await fetchPage(cursor, signal)
        const revision = client.getQueryData<T>(firstKey)?.revision
        // A continuation can discover a newer revision before the next poll.
        if (!signal.aborted && revision === first.data?.revision && page.revision !== revision) {
          void client.resetQueries({ queryKey: firstKey, exact: true })
          setOlder((old) => (old.start === start ? { start, cursors: [] } : old))
        }
        return page
      },
      staleTime: 'static',
      gcTime: 0,
    })),
  })
  const pages = enabled
    ? [first, ...rest].flatMap(({ data }) =>
        data && data.revision === first.data?.revision ? [data] : [],
      )
    : []
  const next = pages.at(-1)?.next_cursor
  const failed = [first, ...rest].find((query) => query.isError)
  return {
    pages,
    loading: first.isPending,
    error: failed?.error ?? null,
    retry: () => void (failed ?? first).refetch(),
    loadMore:
      pages.length === cursors.length + 1 && next
        ? () => setOlder({ start, cursors: [...cursors, next] })
        : undefined,
  }
}
