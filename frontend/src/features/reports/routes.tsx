import type { FeatureRoutes } from '@/app/featureRoutes'

export default {
  workspace: [
    {
      path: 'reports/:reportId',
      lazy: async () => ({ Component: (await import('./ReportPage')).ReportPage }),
    },
  ],
} satisfies FeatureRoutes
