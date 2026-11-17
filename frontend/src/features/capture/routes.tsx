import type { FeatureRoutes } from '@/app/featureRoutes'

export default {
  shell: [
    {
      path: '/capture',
      lazy: async () => ({ Component: (await import('./InboxPage')).InboxPage }),
    },
  ],
} satisfies FeatureRoutes
