import type { FeatureRoutes } from '@/app/featureRoutes'
import { RequireSignIn } from '@/app/guards'

export default {
  public: [
    {
      // A request refused before anyone answered it: open to anyone, signed in or not.
      path: '/oauth/error',
      lazy: async () => ({ Component: (await import('./ErrorPage')).OAuthErrorPage }),
    },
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
