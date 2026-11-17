import type { FeatureRoutes } from '@/app/featureRoutes'

export default {
  workspace: [
    {
      // A new question and a saved conversation share one screen, which stays
      // mounted when a new conversation gets its address: it reads the id itself.
      path: 'ask',
      lazy: async () => ({ Component: (await import('./AskPage')).AskPage }),
      children: [
        { index: true, element: null },
        { path: ':conversationId', element: null },
      ],
    },
    {
      path: 'health/unanswered',
      lazy: async () => ({ Component: (await import('./UnansweredPage')).UnansweredPage }),
    },
  ],
} satisfies FeatureRoutes
