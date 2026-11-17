import type { FeatureRoutes } from '@/app/featureRoutes'

export default {
  workspace: [
    {
      path: 'automations',
      lazy: async () => ({ Component: (await import('./AutomationsPage')).AutomationsPage }),
    },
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
} satisfies FeatureRoutes
