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

let worker: Worker | null = null
let sequence = 0
const waiting = new Map<number, (points: Map<string, Point>) => void>()

function layoutWorker(): Worker | null {
  if (worker || typeof Worker === 'undefined') return worker
  worker = new Worker(new URL('./layout.worker.ts', import.meta.url), { type: 'module' })
  worker.onmessage = (event: MessageEvent<{ id: number; points: [string, Point][] }>) => {
    waiting.get(event.data.id)?.(new Map(event.data.points))
    waiting.delete(event.data.id)
  }
  return worker
}

/**
 * The places of the nodes of a request: at once for a small graph, from a worker for a large one.
 * While the worker works, the places of the last answer for the same `scene` stay (`pending`),
 * so that the drawing does not blink away when a filter changes or more nodes arrive. A request
 * that is replaced before its answer comes is forgotten.
 */
export function useLayout(
  request: LayoutRequest | null,
  scene: string,
): { points: Map<string, Point> | null; pending: boolean } {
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
  useEffect(() => {
    if (!request || inline) return
    const target = layoutWorker()
    if (!target) return
    const id = (sequence += 1)
    let current = true
    waiting.set(id, (points) => {
      if (current) setAnswer({ request, scene, points })
    })
    target.postMessage({ id, request })
    return () => {
      current = false
    }
  }, [request, inline, scene])
  if (!request) return { points: null, pending: false }
  if (inline) return { points: inline, pending: false }
  if (answer?.request === request) return { points: answer.points, pending: false }
  return { points: answer?.scene === scene ? answer.points : null, pending: true }
}
