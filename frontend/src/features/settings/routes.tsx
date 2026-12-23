import { Navigate } from 'react-router'
import type { FeatureRoutes } from '@/app/featureRoutes'
import { settingsPaths } from '@/lib/paths'

const toSettings = {
  lazy: async () => ({ Component: (await import('./redirects')).ToSettings }),
}

/*
 * Settings, one place grouped by who a setting applies to: `/settings/you/…` for the person,
 * `/settings/w/<workspace>/…` for the people of a workspace, `…/p/<project>` for whoever opens
 * a project, `/settings/server/…` for the whole server. Each page is the one each feature
 * already had; the frame around them is the shell's (`shell/SettingsShell`).
 */
export default {
  shell: [
    {
      path: '/settings',
      lazy: async () => ({ Component: (await import('./shell/SettingsShell')).SettingsShell }),
      children: [
        {
          index: true,
          lazy: async () => ({ Component: (await import('./shell/pages')).SettingsIndexRoute }),
        },
        {
          path: 'you',
          lazy: async () => ({ Component: (await import('./shell/pages')).YouFrame }),
          children: [
            { index: true, element: <Navigate to={settingsPaths.you('profile')} replace /> },
            {
              path: 'profile',
              lazy: async () => ({
                Component: (await import('@/features/account/ProfilePage')).ProfilePage,
              }),
            },
            {
              path: 'appearance',
              lazy: async () => ({
                Component: (await import('@/features/account/AppearancePage')).AppearancePage,
              }),
            },
            {
              path: 'notifications',
              lazy: async () => ({
                Component: (
                  await import('@/features/notifications/settings/NotificationSettingsPage')
                ).NotificationSettingsPage,
              }),
            },
            {
              path: 'security',
              lazy: async () => ({
                Component: (await import('@/features/account/SecurityPage')).SecurityPage,
              }),
            },
            {
              path: 'tokens',
              lazy: async () => ({
                Component: (await import('@/features/account/TokensAndAgentsPage'))
                  .TokensAndAgentsPage,
              }),
            },
            {
              path: 'tokens/connect',
              lazy: async () => ({
                Component: (await import('@/features/agents/ConnectAgentPage')).ConnectAgentPage,
              }),
            },
            {
              path: 'capture',
              lazy: async () => ({
                Component: (await import('@/features/capture/CapturePage')).CapturePage,
              }),
            },
          ],
        },
        {
          path: 'w',
          lazy: async () => ({ Component: (await import('./shell/pages')).SpacesPage }),
        },
        {
          path: 'trash',
          lazy: async () => ({ Component: (await import('./trash/TrashPages')).TenancyTrashPage }),
        },
        {
          path: 'w/:ws',
          lazy: async () => ({ Component: (await import('./GeneralPage')).GeneralPage }),
        },
        {
          path: 'w/:ws/general',
          lazy: async () => ({ Component: (await import('./GeneralPage')).GeneralPage }),
        },
        {
          path: 'w/:ws/general/delete',
          lazy: async () => ({
            Component: (await import('./trash/DeleteTenancy')).DeleteWorkspacePage,
          }),
        },
        {
          path: 'w/:ws/people',
          lazy: async () => ({
            Component: (await import('@/features/people/PeoplePage')).PeoplePage,
          }),
        },
        {
          path: 'w/:ws/access',
          lazy: async () => ({ Component: (await import('./AccessPage')).AccessPage }),
        },
        {
          path: 'w/:ws/levels',
          lazy: async () => ({ Component: (await import('./LevelsPage')).LevelsPage }),
        },
        {
          path: 'w/:ws/models',
          lazy: async () => ({ Component: (await import('./ModelsPage')).ModelsPage }),
        },
        {
          path: 'w/:ws/pages',
          lazy: async () => ({
            Component: (await import('./PageDisplaySettings')).WorkspacePagesSettingsPage,
          }),
        },
        {
          path: 'w/:ws/sharing',
          lazy: async () => ({
            Component: (await import('@/features/sharing/PublicLinksPage')).PublicLinksPage,
          }),
        },
        {
          path: 'w/:ws/data',
          lazy: async () => ({ Component: (await import('./DataPage')).DataPage }),
        },
        {
          path: 'w/:ws/calls',
          lazy: async () => ({
            Component: (await import('@/features/calls/CallsSettingsPage')).CallsSettingsPage,
          }),
        },
        {
          path: 'w/:ws/emoji',
          lazy: async () => ({
            Component: (await import('@/features/conversations/emoji/EmojiSettingsPage'))
              .EmojiSettingsPage,
          }),
        },
        {
          path: 'w/:ws/groups',
          lazy: async () => ({
            Component: (await import('@/features/conversations/manage/MentionGroupsPage'))
              .MentionGroupsPage,
          }),
        },
        {
          path: 'w/:ws/bots',
          lazy: async () => ({ Component: (await import('@/features/bots/BotsPage')).BotsPage }),
        },
        {
          path: 'w/:ws/activity',
          lazy: async () => ({ Component: (await import('./ActivityPage')).ActivityPage }),
        },
        {
          path: 'w/:ws/projects',
          lazy: async () => ({ Component: (await import('./shell/pages')).ProjectsListPage }),
        },
        {
          path: 'w/:ws/p/:project',
          lazy: async () => ({ Component: (await import('./shell/pages')).ProjectSettingsFrame }),
        },
        { path: 'server', element: <Navigate to={settingsPaths.server('users')} replace /> },
        {
          path: 'server/workspaces',
          lazy: async () => ({
            Component: (await import('./trash/TrashPages')).ServerWorkspaceTrashPage,
          }),
        },
        {
          path: 'server/users',
          lazy: async () => ({ Component: (await import('@/features/admin/UsersPage')).UsersPage }),
        },
        {
          path: 'server/sign-in',
          lazy: async () => ({
            Component: (await import('@/features/admin/ProvidersPage')).ProvidersPage,
          }),
        },
        {
          path: 'server/appearance',
          lazy: async () => ({
            Component: (await import('@/features/admin/AppearancePage')).AppearancePage,
          }),
        },
        {
          path: 'server/ask',
          lazy: async () => ({ Component: (await import('@/features/admin/AskPage')).AskPage }),
        },
        {
          path: 'server/agents',
          lazy: async () => ({
            Component: (await import('@/features/admin/AgentGuidePage')).AgentGuidePage,
          }),
        },
        {
          path: 'server/sources',
          lazy: async () => ({
            Component: (await import('@/features/admin/InstanceSourcesPage')).InstanceSourcesPage,
          }),
        },
        {
          path: 'server/status',
          lazy: async () => ({
            Component: (await import('@/features/admin/StatusPage')).StatusPage,
          }),
        },
        {
          path: 'server/usage',
          lazy: async () => ({ Component: (await import('@/features/admin/UsagePage')).UsagePage }),
        },
        {
          path: 'server/activity',
          lazy: async () => ({
            Component: (await import('@/features/admin/ActivityPage')).ActivityPage,
          }),
        },
        {
          path: 'server/feedback',
          lazy: async () => ({
            Component: (await import('@/features/admin/FeedbackPage')).FeedbackPage,
          }),
        },
        { path: '*', element: null },
      ],
    },
  ],
  // The addresses of before lead to their place in Settings (the account, the administration,
  // People and a project's settings tab redirect from their own features).
  workspace: [
    { path: 'settings', ...toSettings },
    { path: 'settings/:section', ...toSettings },
    // Projects have their own page now: the old list leads there.
    {
      path: 'settings/projects',
      lazy: async () => ({ Component: (await import('./redirects')).ToAllProjects }),
    },
    { path: 'settings/projects/:project', ...toSettings },
  ],
} satisfies FeatureRoutes
