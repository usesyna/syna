import type { FeatureRoutes } from '@/app/featureRoutes'

export default {
  workspace: [
    {
      path: 'slack-import',
      lazy: async () => ({ Component: (await import('./StartPage')).StartPage }),
    },
    {
      path: 'slack-import/:importId',
      lazy: async () => ({ Component: (await import('./RunPage')).RunPage }),
    },
  ],
} satisfies FeatureRoutes
