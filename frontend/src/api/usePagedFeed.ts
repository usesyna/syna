import { hashKey, useQueries, useQuery } from '@tanstack/react-query'
import { useState } from 'react'

export const pageSize = 50

/** Poll the first page. Older offsets belong to its boundary and are opened on demand. */
export function usePagedFeed<T>(
  key: readonly unknown[],
  fetchPage: (offset: number, signal: AbortSignal) => Promise<T>,
  hasMore: (page: T) => boolean,
  boundary: (page: T) => string | undefined,
  enabled = true,
) {
  const first = useQuery({
    queryKey: [...key, 0],
    queryFn: ({ signal }) => fetchPage(0, signal),
    enabled,
    refetchInterval: 60_000,
  })
  const start = hashKey([...key, enabled && first.data && boundary(first.data)])
  const [older, setOlder] = useState({ start, count: 0 })
  const count = older.start === start ? older.count : 0
  if (older.start !== start) setOlder({ start, count: 0 })
  const rest = useQueries({
    queries: Array.from({ length: count }, (_, index) => {
      const offset = (index + 1) * pageSize
      return {
        queryKey: [...key, offset, start],
        queryFn: ({ signal }: { signal: AbortSignal }) => fetchPage(offset, signal),
        staleTime: Infinity,
      }
    }),
  })
  const pages = [first, ...rest].flatMap((query) => (query.data ? [query.data] : []))
  const last = pages.at(-1)
  const failed = [first, ...rest].find((query) => query.isError)
  return {
    pages,
    loading: first.isPending,
    error: failed?.error ?? null,
    retry: () => void (failed ?? first).refetch(),
    loadMore:
      pages.length === count + 1 && last && hasMore(last)
        ? () => setOlder({ start, count: count + 1 })
        : undefined,
  }
}
