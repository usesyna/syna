import type { FeatureRoutes } from '@/app/featureRoutes'
import { RequireSignIn } from '@/app/guards'

export default {
  public: [
    {
      // Opened by the app in the browser: only for a signed-in person, and sign-in comes back here.
      element: <RequireSignIn />,
      children: [
        {
          path: '/app/authorize',
          lazy: async () => ({ Component: (await import('./AuthorizePage')).AuthorizePage }),
        },
      ],
    },
  ],
} satisfies FeatureRoutes
