import type { FeatureRoutes } from '@/app/featureRoutes'

export default {
  workspace: [
    {
      path: 'access-review',
      lazy: async () => ({ Component: (await import('./ReviewPage')).ReviewPage }),
    },
  ],
} satisfies FeatureRoutes
