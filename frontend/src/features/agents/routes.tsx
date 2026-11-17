import type { FeatureRoutes } from '@/app/featureRoutes'

export default {
  shell: [
    {
      path: '/connect-agent',
      lazy: async () => ({
        Component: (await import('./ConnectAgentPage')).ConnectAgentPage,
      }),
    },
  ],
} satisfies FeatureRoutes
