import type { FeatureRoutes } from '@/app/featureRoutes'
import { RequireSignIn } from '@/app/guards'

export default {
  public: [
    {
      // Outside the app shell, but only for a signed-in person: sign-in comes back here.
      element: <RequireSignIn />,
      children: [
        {
          path: '/oauth/consent',
          lazy: async () => ({ Component: (await import('./ConsentPage')).ConsentPage }),
        },
      ],
    },
  ],
} satisfies FeatureRoutes
