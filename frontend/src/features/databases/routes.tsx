import type { FeatureRoutes } from '@/app/featureRoutes'

export default {
  public: [
    {
      path: '/share/form/:token',
      lazy: async () => ({ Component: (await import('./forms/FormPages')).PublicFormPage }),
    },
  ],
  shell: [
    {
      path: '/forms/:viewId',
      lazy: async () => ({ Component: (await import('./forms/FormPages')).InternalFormPage }),
    },
  ],
} satisfies FeatureRoutes
