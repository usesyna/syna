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
          path: 'agents',
          lazy: async () => ({
            Component: (await import('@/features/agents/ConnectAgentPage')).ConnectAgentPage,
          }),
        },
        {
          path: 'access',
          lazy: async () => ({ Component: (await import('./AccessPage')).AccessPage }),
        },
        {
          path: 'levels',
          lazy: async () => ({ Component: (await import('./LevelsPage')).LevelsPage }),
        },
        {
          path: 'models',
          lazy: async () => ({ Component: (await import('./ModelsPage')).ModelsPage }),
        },
        {
          path: 'activity',
          lazy: async () => ({ Component: (await import('./ActivityPage')).ActivityPage }),
        },
        {
          path: 'data',
          lazy: async () => ({ Component: (await import('./DataPage')).DataPage }),
        },
        {
          path: 'calls',
          lazy: async () => ({
            Component: (await import('@/features/calls/CallsSettingsPage')).CallsSettingsPage,
          }),
        },
        {
          path: 'emoji',
          lazy: async () => ({
            Component: (await import('@/features/conversations/emoji/EmojiSettingsPage'))
              .EmojiSettingsPage,
          }),
        },
        {
          path: 'bots',
          lazy: async () => ({
            Component: (await import('@/features/bots/BotsPage')).BotsPage,
          }),
        },
        {
          path: 'sharing',
          lazy: async () => ({
            Component: (await import('@/features/sharing/PublicLinksPage')).PublicLinksPage,
          }),
        },
      ],
    },
    // Projects have their own page now: the old settings addresses lead there.
    {
      path: 'settings/projects',
      lazy: async () => ({ Component: (await import('./redirects')).ToAllProjects }),
    },
    {
      path: 'settings/projects/:project',
      lazy: async () => ({ Component: (await import('./redirects')).ToProjectSettings }),
    },
  ],
} satisfies FeatureRoutes
