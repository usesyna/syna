import type { Query, QueryClient, QueryFunctionContext, QueryKey } from '@tanstack/react-query'
import type { RealtimeFrame } from './realtime'

const snapshots = new WeakMap<Query, string>()

export const snapshotHeader = 'Syna-Realtime-Snapshot'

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
