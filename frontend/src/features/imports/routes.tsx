import type { FeatureRoutes } from '@/app/featureRoutes'

export default {
  workspace: [
    {
      path: 'p/:project/import',
      lazy: async () => ({ Component: (await import('./ImportPage')).ImportStartPage }),
    },
    {
      path: 'p/:project/import/:importId',
      lazy: async () => ({ Component: (await import('./ImportPage')).ImportRunPage }),
    },
  ],
} satisfies FeatureRoutes
