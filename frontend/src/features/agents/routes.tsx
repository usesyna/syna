import type { FeatureRoutes } from '@/app/featureRoutes'

export default {
  shell: [
    {
      // The guided setup lives in the workspace settings now; old links still lead there.
      path: '/connect-agent',
      lazy: async () => ({
        Component: (await import('./ConnectAgentRedirect')).ConnectAgentRedirect,
      }),
    },
  ],
} satisfies FeatureRoutes
