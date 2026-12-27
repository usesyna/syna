import type { FeatureRoutes } from '@/app/featureRoutes'

export default {
  workspace: [
    {
      path: 'requests/:requestId',
      lazy: async () => ({ Component: (await import('./RequestPage')).RequestPage }),
    },
  ],
} satisfies FeatureRoutes
