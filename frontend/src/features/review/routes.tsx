import type { RouteObject } from 'react-router'
import type { FeatureRoutes } from '@/app/featureRoutes'

const review: RouteObject[] = [
  {
    path: 'review',
    lazy: async () => ({ Component: (await import('./ReviewPage')).ReviewPage }),
  },
  {
    path: 'review/contradictions',
    lazy: async () => ({
      Component: (await import('./ContradictionsPage')).ContradictionsPage,
    }),
  },
]

/**
 * The review inbox is a tab of "All projects" and of each project: the projects
 * feature mounts these routes under its two layouts.
 */
export const reviewTool = { workspace: review, project: review }

export default {} satisfies FeatureRoutes
