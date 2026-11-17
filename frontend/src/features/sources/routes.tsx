import type { FeatureRoutes } from '@/app/featureRoutes'

export default {
  workspace: [
    {
      path: 'sources',
      lazy: async () => ({ Component: (await import('./SourcesPage')).SourcesPage }),
    },
    {
      path: 'sources/new',
      lazy: async () => ({ Component: (await import('./CatalogPage')).CatalogPage }),
    },
    {
      path: 'sources/new/:connector',
      lazy: async () => ({ Component: (await import('./SetupPage')).SetupPage }),
    },
    {
      path: 'sources/:connectionId',
      lazy: async () => ({ Component: (await import('./ConnectionPage')).ConnectionPage }),
    },
  ],
} satisfies FeatureRoutes
