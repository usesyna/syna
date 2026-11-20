import type { FeatureRoutes } from '@/app/featureRoutes'

const toSettings = {
  lazy: async () => ({
    Component: (await import('@/features/settings/redirects')).ToSettings,
  }),
}

/** People is a page of each workspace's settings, for every member: the old address leads there. */
export default {
  workspace: [{ path: 'people', ...toSettings }],
} satisfies FeatureRoutes
