import type { FeatureRoutes } from '@/app/featureRoutes'

export default {
  workspace: [
    {
      path: 'comments',
      lazy: async () => ({ Component: (await import('./MyCommentsPage')).MyCommentsPage }),
    },
  ],
} satisfies FeatureRoutes
