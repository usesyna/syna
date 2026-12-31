import type { FeatureRoutes } from '@/app/featureRoutes'

export default {
  workspace: [
    {
      path: 'atlassian-import',
      lazy: async () => ({ Component: (await import('./StartPage')).StartPage }),
    },
    {
      path: 'atlassian-import/:importId',
      lazy: async () => ({ Component: (await import('./RunPage')).RunPage }),
    },
  ],
} satisfies FeatureRoutes
