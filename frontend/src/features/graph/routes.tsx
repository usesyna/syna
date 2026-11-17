import type { FeatureRoutes } from '@/app/featureRoutes'

export default {
  workspace: [
    {
      path: 'graph',
      // The layout step is loaded with the route, not with the app.
      lazy: async () => ({ Component: (await import('./GraphPage')).GraphPage }),
    },
  ],
} satisfies FeatureRoutes
