import type { FeatureRoutes } from '@/app/featureRoutes'

export default {
  public: [
    {
      path: '/login',
      lazy: async () => ({ Component: (await import('./LoginPage')).LoginPage }),
    },
  ],
} satisfies FeatureRoutes
