import type { FeatureRoutes } from '@/app/featureRoutes'

export default {
  workspace: [
    {
      path: 'review',
      lazy: async () => ({ Component: (await import('./ReviewPage')).ReviewPage }),
    },
  ],
} satisfies FeatureRoutes
