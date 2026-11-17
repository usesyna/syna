import type { FeatureRoutes } from '@/app/featureRoutes'

export default {
  public: [
    {
      path: '/email/unsubscribe',
      lazy: async () => ({ Component: (await import('./UnsubscribePage')).UnsubscribePage }),
    },
  ],
  workspace: [
    {
      path: 'notifications',
      lazy: async () => ({ Component: (await import('./NotificationsPage')).NotificationsPage }),
    },
  ],
} satisfies FeatureRoutes
