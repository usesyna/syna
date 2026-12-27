import { AUTHORIZE } from './model'
import type { FeatureRoutes } from '@/app/featureRoutes'

export default {
  public: [
    {
      // Opened by the app in the browser. It asks for a signed-in person by itself: what it
      // says once the app is in must stay when this browser is signed out.
      path: AUTHORIZE,
      lazy: async () => ({ Component: (await import('./AuthorizePage')).AuthorizePage }),
    },
  ],
} satisfies FeatureRoutes
