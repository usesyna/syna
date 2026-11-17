import type { FeatureRoutes } from '@/app/featureRoutes'

export default {
  workspace: [
    {
      path: 'p/:project/whiteboards/:whiteboardId',
      lazy: async () => ({
        Component: (await import('./board/WhiteboardRoute')).WhiteboardRoute,
      }),
    },
  ],
} satisfies FeatureRoutes
