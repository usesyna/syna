import type { RouteObject } from 'react-router'
import type { FeatureRoutes } from '@/app/featureRoutes'

const automations: RouteObject = {
  path: 'automations',
  lazy: async () => ({ Component: (await import('./AutomationsPage')).AutomationsPage }),
}

/**
 * Automations are a tab of "All projects" (with a rule) and of each project: the
 * projects feature mounts these routes.
 */
export const automationsTool = {
  workspace: [
    automations,
    {
      path: 'automations/:ruleId',
      lazy: async () => ({ Component: (await import('./RulePage')).RulePage }),
    },
  ],
  project: [automations],
} satisfies { workspace: RouteObject[]; project: RouteObject[] }

/** The rule editor is a page of its own, without the header and tabs of the projects. */
const editor = async () => ({ Component: (await import('./RuleEditorPage')).RuleEditorPage })

export default {
  workspace: [
    { path: 'automations/new', lazy: editor },
    { path: 'automations/:ruleId/edit', lazy: editor },
  ],
} satisfies FeatureRoutes
