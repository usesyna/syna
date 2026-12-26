import type { FeatureRoutes } from '@/app/featureRoutes'

export default {
  shell: [
    {
      path: '/servers/:serverId',
      lazy: async () => ({ Component: (await import('./LinkedLayout')).LinkedLayout }),
      children: [
        {
          index: true,
          lazy: async () => ({ Component: (await import('./LinkedHome')).LinkedHome }),
        },
        {
          path: 'w/:workspaceId/p/:projectId',
          lazy: async () => ({ Component: (await import('./LinkedProject')).LinkedProject }),
        },
        {
          path: 'pages/:pageId',
          lazy: async () => ({ Component: (await import('./LinkedPage')).LinkedPage }),
        },
        {
          path: 'databases/:databaseId',
          lazy: async () => ({ Component: (await import('./LinkedDatabase')).LinkedDatabase }),
        },
        {
          path: 'search',
          lazy: async () => ({ Component: (await import('./LinkedSearch')).LinkedSearch }),
        },
        {
          path: 'notifications',
          lazy: async () => ({
            Component: (await import('./LinkedNotifications')).LinkedNotifications,
          }),
        },
      ],
    },
  ],
} satisfies FeatureRoutes
