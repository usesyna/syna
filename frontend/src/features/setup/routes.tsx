import type { FeatureRoutes } from '@/app/featureRoutes'

export default {
  public: [
    {
      path: '/setup',
      lazy: async () => ({ Component: (await import('./SetupPage')).SetupPage }),
    },
  ],
} satisfies FeatureRoutes
