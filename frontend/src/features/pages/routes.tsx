import type { FeatureRoutes } from '@/app/featureRoutes'

export default {
  workspace: [
    {
      path: 'p/:project/pages/:pageId',
      lazy: async () => ({ Component: (await import('./page/PageRoute')).PageRoute }),
    },
    {
      path: 'p/:project/trash',
      lazy: async () => ({ Component: (await import('./trash/TrashPage')).TrashPage }),
    },
  ],
} satisfies FeatureRoutes
