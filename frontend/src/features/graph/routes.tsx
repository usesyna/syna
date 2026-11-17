import type { RouteObject } from 'react-router'
import type { FeatureRoutes } from '@/app/featureRoutes'

const graph: RouteObject = {
  path: 'graph',
  // The layout step is loaded with the route, not with the app.
  lazy: async () => ({ Component: (await import('./GraphPage')).GraphPage }),
}

/** The graph is a tab of "All projects" and of each project: the projects feature mounts it. */
export const graphTool = { workspace: [graph], project: [graph] }

export default {} satisfies FeatureRoutes
