import { layoutNeighbourhood, layoutOverview } from './layout'
import type { LayoutRequest } from './useLayout'

const scope = self as unknown as {
  onmessage: ((event: MessageEvent<{ id: number; request: LayoutRequest }>) => void) | null
  postMessage: (message: unknown) => void
}

/** The layout of a large graph, off the main thread: the page stays responsive meanwhile. */
scope.onmessage = (event) => {
  const { id, request } = event.data
  const points =
    request.kind === 'overview'
      ? layoutOverview(request.nodes, request.edges)
      : layoutNeighbourhood(request.nodes, request.edges, request.centerId)
  scope.postMessage({ id, points: [...points] })
}
