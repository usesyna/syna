import type { FeatureRoutes } from '@/app/featureRoutes'

export default {
  workspace: [
    {
      path: 'shared/:grantId/:pageId?',
      lazy: async () => ({ Component: (await import('./SharedPageRoute')).SharedPageRoute }),
    },
  ],
} satisfies FeatureRoutes
