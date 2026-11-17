import type { FeatureRoutes } from '@/app/featureRoutes'

export default {
  workspace: [
    {
      path: 'p/:project',
      lazy: async () => ({ Component: (await import('./ProjectHomePage')).ProjectHomePage }),
    },
  ],
} satisfies FeatureRoutes
