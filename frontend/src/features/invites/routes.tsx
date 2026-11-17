import type { FeatureRoutes } from '@/app/featureRoutes'

export default {
  public: [
    {
      path: '/invite/:token',
      lazy: async () => ({ Component: (await import('./AcceptInvitePage')).AcceptInvitePage }),
    },
  ],
} satisfies FeatureRoutes
