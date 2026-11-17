import type { FeatureRoutes } from '@/app/featureRoutes'

export default {
  shell: [
    {
      path: '/account',
      lazy: async () => ({ Component: (await import('./AccountLayout')).AccountLayout }),
      children: [
        {
          index: true,
          lazy: async () => ({ Component: (await import('./ProfilePage')).ProfilePage }),
        },
        {
          path: 'security',
          lazy: async () => ({ Component: (await import('./SecurityPage')).SecurityPage }),
        },
        {
          path: 'capture',
          lazy: async () => ({
            Component: (await import('@/features/capture/CapturePage')).CapturePage,
          }),
        },
        {
          path: 'notifications',
          lazy: async () => ({
            Component: (await import('@/features/notifications/settings/NotificationSettingsPage'))
              .NotificationSettingsPage,
          }),
        },
        {
          path: 'tokens',
          lazy: async () => ({ Component: (await import('./TokensPage')).TokensPage }),
        },
      ],
    },
  ],
} satisfies FeatureRoutes
