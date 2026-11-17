import type { FeatureRoutes } from '@/app/featureRoutes'

export default {
  workspace: [
    {
      path: 'people',
      lazy: async () => ({ Component: (await import('./PeoplePage')).PeoplePage }),
    },
  ],
} satisfies FeatureRoutes
