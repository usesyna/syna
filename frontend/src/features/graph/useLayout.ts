import { useEffect, useMemo, useState } from 'react'
import { layoutNeighbourhood, layoutOverview } from './layout'
import type { Point } from './layout'
import type { GraphEdge } from './model'

export type LayoutRequest =
  | { kind: 'overview'; nodes: { id: string; radius: number }[]; edges: GraphEdge[] }
  | {
      kind: 'neighbourhood'
      nodes: { id: string; radius: number; group?: string }[]
      edges: GraphEdge[]
      centerId: string
    }

/** Up to this many nodes the layout is quick enough to run right away, on the main thread. */
const INLINE_NODES = 400

function run(request: LayoutRequest): Map<string, Point> {
  return request.kind === 'overview'
    ? layoutOverview(request.nodes, request.edges)
    : layoutNeighbourhood(request.nodes, request.edges, request.centerId)
}

interface Waiting {
  request: LayoutRequest
  done: (points: Map<string, Point>) => void
  fail: () => void
}

let worker: Worker | null = null
let sequence = 0
const waiting = new Map<number, Waiting>()

function layoutWorker(): Worker | null {
  if (worker || typeof Worker === 'undefined') return worker
  const created = new Worker(new URL('./layout.worker.ts', import.meta.url), { type: 'module' })
  created.onmessage = (event: MessageEvent<{ id: number; points: [string, Point][] }>) => {
    const entry = waiting.get(event.data.id)
    waiting.delete(event.data.id)
    entry?.done(new Map(event.data.points))
  }
  // A worker that fails is not used again: the requests it held are given up, the next gets another.
  created.onerror = () => {
    const lost = [...waiting.values()]
    waiting.clear()
    dropWorker()
    for (const entry of lost) entry.fail()
  }
  worker = created
  return worker
}

function dropWorker() {
  worker?.terminate()
  worker = null
}

/**
 * A worker answers one request after the other, so a request that nobody waits for any more would
 * still be worked out before the next: the worker is stopped instead, and the requests that remain
 * go to a new one.
 */
function forget(id: number) {
  if (!waiting.delete(id)) return
  dropWorker()
  for (const [other, entry] of waiting)
    layoutWorker()?.postMessage({ id: other, request: entry.request })
}

/**
 * The places of the nodes of a request: at once for a small graph, from a worker for a large one.
 * While the worker works, the places of the last answer for the same `scene` stay (`pending`),
 * so that the drawing does not blink away when a filter changes or more nodes arrive. A request
 * that is replaced before its answer comes is forgotten, and the worker does not work it out. If
 * the worker fails, `failed` is set until the request changes.
 */
export function useLayout(
  request: LayoutRequest | null,
  scene: string,
): { points: Map<string, Point> | null; pending: boolean; failed: boolean } {
  const inline = useMemo(
    () =>
      request && (request.nodes.length <= INLINE_NODES || typeof Worker === 'undefined')
        ? run(request)
        : null,
    [request],
  )
  const [answer, setAnswer] = useState<{
    request: LayoutRequest
    scene: string
    points: Map<string, Point>
  }>()
  const [failure, setFailure] = useState<LayoutRequest>()
  useEffect(() => {
    if (!request || inline) return
    const target = layoutWorker()
    if (!target) return
    const id = (sequence += 1)
    waiting.set(id, {
      request,
      done: (points) => setAnswer({ request, scene, points }),
      fail: () => setFailure(request),
    })
    target.postMessage({ id, request })
    return () => forget(id)
  }, [request, inline, scene])
  if (!request) return { points: null, pending: false, failed: false }
  if (inline) return { points: inline, pending: false, failed: false }
  if (answer?.request === request) return { points: answer.points, pending: false, failed: false }
  const kept = answer?.scene === scene ? answer.points : null
  return { points: kept, pending: failure !== request, failed: failure === request }
}
