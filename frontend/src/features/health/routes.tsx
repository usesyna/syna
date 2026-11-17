import type { FeatureRoutes } from '@/app/featureRoutes'

export default {
  workspace: [
    {
      path: 'health',
      lazy: async () => ({ Component: (await import('./StalePagesPage')).StalePagesPage }),
    },
  ],
} satisfies FeatureRoutes
