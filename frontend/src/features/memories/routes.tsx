import type { RouteObject } from 'react-router'
import type { FeatureRoutes } from '@/app/featureRoutes'

const memories: RouteObject = {
  path: 'memories',
  lazy: async () => ({ Component: (await import('./MemoriesPage')).MemoriesPage }),
}

/**
 * The memories are a tab of "All projects" (with the trash and an item's own
 * page) and of each project: the projects feature mounts these routes.
 */
export const memoriesTool = {
  workspace: [
    memories,
    {
      path: 'memories/trash',
      lazy: async () => ({ Component: (await import('./TrashPage')).TrashPage }),
    },
    {
      path: 'memories/:itemId',
      lazy: async () => ({ Component: (await import('./MemoryPage')).MemoryPage }),
    },
  ],
  project: [memories],
} satisfies { workspace: RouteObject[]; project: RouteObject[] }

export default {} satisfies FeatureRoutes
