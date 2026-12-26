import type { FeatureRoutes } from '@/app/featureRoutes'
import { automationsTool } from '@/features/automations/routes'
import { filesTool } from '@/features/files/routes'
import { graphTool } from '@/features/graph/routes'
import { healthTool } from '@/features/health/routes'
import { memoriesTool } from '@/features/memories/routes'
import { reviewTool } from '@/features/review/routes'
import { skillsTool } from '@/features/skills/routes'
import { sourcesTool } from '@/features/sources/routes'

const tools = [
  reviewTool,
  memoriesTool,
  filesTool,
  automationsTool,
  sourcesTool,
  healthTool,
  graphTool,
]

export default {
  workspace: [
    {
      // "All projects": one layout above the overview and the workspace-wide tools,
      // which keep their addresses, so the header and the tabs stay while switching.
      lazy: async () => ({ Component: (await import('./AllProjectsLayout')).AllProjectsLayout }),
      children: [
        {
          path: 'projects',
          lazy: async () => ({ Component: (await import('./AllProjectsPage')).AllProjectsPage }),
        },
        ...tools.flatMap((tool) => tool.workspace),
      ],
    },
    {
      path: 'p/:project',
      lazy: async () => ({ Component: (await import('./ProjectLayout')).ProjectLayout }),
      children: [
        {
          index: true,
          lazy: async () => ({ Component: (await import('./ProjectHomePage')).ProjectHomePage }),
        },
        {
          path: 'overview',
          lazy: async () => ({
            Component: (await import('./ProjectHomePage')).ProjectOverviewPage,
          }),
        },
        ...tools.flatMap((tool) => tool.project),
        {
          path: 'databases',
          lazy: async () => ({
            Component: (await import('@/features/databases/overview/DatabaseMapPage'))
              .DatabaseMapPage,
          }),
        },
        ...skillsTool.project,
        {
          path: 'site',
          lazy: async () => ({
            Component: (await import('@/features/sites/ProjectSite')).ProjectSite,
          }),
        },
        {
          // A project's settings live in Settings now, with every other.
          path: 'settings',
          lazy: async () => ({
            Component: (await import('@/features/settings/redirects')).ToSettings,
          }),
        },
      ],
    },
  ],
} satisfies FeatureRoutes
