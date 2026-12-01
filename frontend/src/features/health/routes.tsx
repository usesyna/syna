import type { RouteObject } from 'react-router'
import type { FeatureRoutes } from '@/app/featureRoutes'

const health: RouteObject[] = [
  {
    path: 'health',
    lazy: async () => ({ Component: (await import('./StalePagesPage')).StalePagesPage }),
  },
  {
    path: 'health/contradictions',
    lazy: async () => ({
      Component: (await import('./ContradictionsHealthPage')).ContradictionsHealthPage,
    }),
  },
  {
    path: 'health/unanswered',
    lazy: async () => ({
      Component: (await import('@/features/ask/UnansweredPage')).UnansweredPage,
    }),
  },
]

/**
 * Knowledge health (pages gone stale, questions without an answer, facts that
 * disagree) is a tab of
 * "All projects" and of each project: the projects feature mounts these routes.
 */
export const healthTool = { workspace: health, project: health }

export default {} satisfies FeatureRoutes
