import type { FeatureRoutes } from '@/app/featureRoutes'

export default {
  public: [
    {
      path: '/s/:slug/:item?',
      lazy: async () => ({ Component: (await import('./SiteShell')).SiteShell }),
    },
  ],
} satisfies FeatureRoutes
