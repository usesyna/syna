import type { FeatureRoutes } from '@/app/featureRoutes'

export default {
  workspace: [
    {
      path: 'memories',
      lazy: async () => ({ Component: (await import('./MemoriesPage')).MemoriesPage }),
    },
    {
      path: 'memories/trash',
      lazy: async () => ({ Component: (await import('./TrashPage')).TrashPage }),
    },
    {
      path: 'memories/:itemId',
      lazy: async () => ({ Component: (await import('./MemoryPage')).MemoryPage }),
    },
  ],
} satisfies FeatureRoutes
