import type { FeatureRoutes } from '@/app/featureRoutes'

export default {
  workspace: [
    { path: 'tasks', lazy: async () => ({ Component: (await import('./TasksPage')).TasksPage }) },
  ],
} satisfies FeatureRoutes
