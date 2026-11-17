import type { FeatureRoutes } from '@/app/featureRoutes'

export default {
  public: [
    {
      path: '/share/:token/:pageId?',
      lazy: async () => ({ Component: (await import('./public/PublicPage')).PublicPage }),
    },
  ],
} satisfies FeatureRoutes
