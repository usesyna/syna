import type { FeatureRoutes } from '@/app/featureRoutes'

const toSettings = {
  lazy: async () => ({
    Component: (await import('@/features/settings/redirects')).ToSettings,
  }),
}

/** Instance administration lives in Settings, under Server: the old addresses lead there. */
export default {
  shell: [
    { path: '/admin', ...toSettings },
    { path: '/admin/:section', ...toSettings },
  ],
} satisfies FeatureRoutes
