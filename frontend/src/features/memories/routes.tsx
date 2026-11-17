import type { FeatureRoutes } from '@/app/featureRoutes'

export default {
  workspace: [
    {
      path: 'memories',
      lazy: async () => ({ Component: (await import('./MemoriesPage')).MemoriesPage }),
    },
  ],
} satisfies FeatureRoutes
