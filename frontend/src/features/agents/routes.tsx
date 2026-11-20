import type { FeatureRoutes } from '@/app/featureRoutes'

const toSettings = {
  lazy: async () => ({
    Component: (await import('@/features/settings/redirects')).ToSettings,
  }),
}

/** The guided setup lives in Settings, under Tokens and agents; old links still lead there. */
export default {
  shell: [{ path: '/connect-agent', ...toSettings }],
} satisfies FeatureRoutes
