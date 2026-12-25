import type { FeatureRoutes } from '@/app/featureRoutes'

const toSettings = {
  lazy: async () => ({ Component: (await import('./redirects')).ToSettings }),
}

/*
 * Settings, one place grouped by who a setting applies to: `/settings/you/…` for the person,
 * `/settings/w/<workspace>/…` for the people of a workspace, `…/p/<project>` for whoever opens
 * a project, `/settings/server/…` for the whole server. The shell reads the address and draws
 * its page (`shell/SettingsShell`, `pages/`).
 */
export default {
  shell: [
    {
      path: '/settings',
      lazy: async () => ({ Component: (await import('./shell/SettingsShell')).SettingsShell }),
      children: [
        { index: true, element: null },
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
