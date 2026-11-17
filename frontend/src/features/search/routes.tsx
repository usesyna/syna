import type { FeatureRoutes } from '@/app/featureRoutes'

export default {
  workspace: [
    {
      path: 'search',
      lazy: async () => ({ Component: (await import('./SearchPage')).SearchPage }),
    },
  ],
} satisfies FeatureRoutes
