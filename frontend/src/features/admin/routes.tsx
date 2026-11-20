import type { FeatureRoutes } from '@/app/featureRoutes'

export default {
  shell: [
    {
      path: '/admin',
      lazy: async () => ({ Component: (await import('./AdminPage')).AdminLayout }),
      children: [
        {
          index: true,
          lazy: async () => ({ Component: (await import('./UsersPage')).UsersPage }),
        },
        {
          path: 'sign-in',
          lazy: async () => ({ Component: (await import('./ProvidersPage')).ProvidersPage }),
        },
        {
          path: 'appearance',
          lazy: async () => ({ Component: (await import('./AppearancePage')).AppearancePage }),
        },
        {
          path: 'status',
          lazy: async () => ({ Component: (await import('./StatusPage')).StatusPage }),
        },
        {
          path: 'usage',
          lazy: async () => ({ Component: (await import('./UsagePage')).UsagePage }),
        },
        {
          path: 'activity',
          lazy: async () => ({ Component: (await import('./ActivityPage')).ActivityPage }),
        },
        {
          path: 'feedback',
          lazy: async () => ({ Component: (await import('./FeedbackPage')).FeedbackPage }),
        },
      ],
    },
  ],
} satisfies FeatureRoutes
