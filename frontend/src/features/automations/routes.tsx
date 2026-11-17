import type { RouteObject } from 'react-router'
import type { FeatureRoutes } from '@/app/featureRoutes'

const automations: RouteObject = {
  path: 'automations',
  lazy: async () => ({ Component: (await import('./AutomationsPage')).AutomationsPage }),
}

/**
 * Automations are a tab of "All projects" (with a rule and its editor) and of
 * each project: the projects feature mounts these routes.
 */
export const automationsTool = {
  workspace: [
    automations,
    {
      path: 'automations/new',
      lazy: async () => ({ Component: (await import('./RuleEditorPage')).RuleEditorPage }),
    },
    {
      path: 'automations/:ruleId',
      lazy: async () => ({ Component: (await import('./RulePage')).RulePage }),
    },
    {
      path: 'automations/:ruleId/edit',
      lazy: async () => ({ Component: (await import('./RuleEditorPage')).RuleEditorPage }),
    },
  ],
  project: [automations],
} satisfies { workspace: RouteObject[]; project: RouteObject[] }

export default {} satisfies FeatureRoutes
