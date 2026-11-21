import type { FeatureRoutes } from '@/app/featureRoutes'

export default {
  workspace: [
    { path: 'inbox', lazy: async () => ({ Component: (await import('./InboxPage')).InboxPage }) },
  ],
} satisfies FeatureRoutes
