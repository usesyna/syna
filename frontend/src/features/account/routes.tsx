import type { FeatureRoutes } from '@/app/featureRoutes'

const toSettings = {
  lazy: async () => ({
    Component: (await import('@/features/settings/redirects')).ToSettings,
  }),
}

/** The account pages live in Settings, under You: the old addresses lead there. */
export default {
  shell: [
    { path: '/account', ...toSettings },
    { path: '/account/:section', ...toSettings },
  ],
} satisfies FeatureRoutes
