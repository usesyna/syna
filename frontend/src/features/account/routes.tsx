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
          path: 'tokens',
          lazy: async () => ({ Component: (await import('./TokensPage')).TokensPage }),
        },
      ],
    },
  ],
} satisfies FeatureRoutes
