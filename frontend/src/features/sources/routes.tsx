import type { FeatureRoutes } from '@/app/featureRoutes'

export default {
  workspace: [
    {
      path: 'sources',
      lazy: async () => ({ Component: (await import('./SourcesPage')).SourcesPage }),
    },
  ],
} satisfies FeatureRoutes
