import type { Query, QueryClient, QueryFunctionContext, QueryKey } from '@tanstack/react-query'
import type { RealtimeFrame } from './realtime'
import { unwrap } from './client'

const snapshots = new WeakMap<Query, string>()

export const snapshotHeader = 'Syna-Realtime-Snapshot'

export async function withSnapshot<T>(
  request: Parameters<typeof unwrap<T>>[0],
  stamp: (data: T, snapshot: string) => T,
) {
  let snapshot: string | null = null
  const data = await unwrap(request, (response) => {
    snapshot = response.headers.get(snapshotHeader)
  })
  return snapshot ? stamp(data, snapshot) : data
}

export function recordSnapshot({ client, queryKey }: QueryFunctionContext, signal?: AbortSignal) {
  return (response: Response) => {
    const query = client.getQueryCache().find({ queryKey })
    const position = response.headers.get(snapshotHeader)
    if (!query || signal?.aborted) return
    if (position) snapshots.set(query, position)
    else snapshots.delete(query)
  }
}

/** Durable frames and HTTP snapshots share the same UTC stream watermark. */
export function followsSnapshot(frame: RealtimeFrame | undefined, snapshot: string | undefined) {
  return !snapshot || frame?.seq == null || (frame.at != null && frame.at > snapshot)
}

export function followsQuerySnapshot(
  client: QueryClient,
  queryKey: QueryKey,
  frame: RealtimeFrame | undefined,
) {
  const query = client.getQueryCache().find({ queryKey })
  return followsSnapshot(frame, query && snapshots.get(query))
}
