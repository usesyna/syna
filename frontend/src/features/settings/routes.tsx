import type { FeatureRoutes } from '@/app/featureRoutes'

export default {
  workspace: [
    {
      path: 'settings',
      lazy: async () => ({ Component: (await import('./SettingsLayout')).SettingsLayout }),
      children: [
        {
          index: true,
          lazy: async () => ({ Component: (await import('./GeneralPage')).GeneralPage }),
        },
        {
          path: 'levels',
          lazy: async () => ({ Component: (await import('./LevelsPage')).LevelsPage }),
        },
      ],
    },
  ],
} satisfies FeatureRoutes
