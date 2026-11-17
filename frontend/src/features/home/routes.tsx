import type { FeatureRoutes } from '@/app/featureRoutes'

export default {
  workspace: [
    {
      index: true,
      lazy: async () => ({ Component: (await import('./HomePage')).HomePage }),
    },
  ],
} satisfies FeatureRoutes
