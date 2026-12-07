import type { RouteObject } from 'react-router'
import type { FeatureRoutes } from '@/app/featureRoutes'

/** The list and the agents page are a tab of each project: the projects feature mounts them. */
export const skillsTool = {
  project: [
    {
      path: 'skills',
      lazy: async () => ({ Component: (await import('./SkillsPage')).SkillsPage }),
    },
    {
      path: 'skills/agents',
      lazy: async () => ({ Component: (await import('./SkillAgentsPage')).SkillAgentsPage }),
    },
  ],
} satisfies { project: RouteObject[] }

/** A skill is a page of its own, without the header and tabs of its project. */
export default {
  workspace: [
    {
      path: 'p/:project/skills/:skillId',
      lazy: async () => ({ Component: (await import('./SkillLayout')).SkillLayout }),
      children: [
        {
          index: true,
          lazy: async () => ({ Component: (await import('./SkillEditor')).SkillEditor }),
        },
        {
          path: 'review',
          lazy: async () => ({ Component: (await import('./SkillReviewPage')).SkillReviewPage }),
        },
        {
          path: 'versions',
          lazy: async () => ({
            Component: (await import('./SkillVersionsPage')).SkillVersionsPage,
          }),
        },
        {
          path: 'usage',
          lazy: async () => ({ Component: (await import('./SkillUsagePage')).SkillUsagePage }),
        },
      ],
    },
  ],
} satisfies FeatureRoutes
