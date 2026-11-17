import type { FeatureRoutes } from '@/app/featureRoutes'

export default {
  // The page the bookmarklet opens in a window of its own: outside the app shell, signing in first.
  public: [
    {
      path: '/capture/new',
      lazy: async () => ({ Component: (await import('./NewCapturePage')).NewCapturePage }),
    },
  ],
  shell: [
    {
      path: '/capture',
      lazy: async () => ({ Component: (await import('./InboxPage')).InboxPage }),
    },
  ],
} satisfies FeatureRoutes
