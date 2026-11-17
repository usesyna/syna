import type { FeatureRoutes } from '@/app/featureRoutes'

export default {
  workspace: [
    {
      path: 'ask',
      lazy: async () => ({ Component: (await import('./AskPage')).AskPage }),
    },
  ],
} satisfies FeatureRoutes
