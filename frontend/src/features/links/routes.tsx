import type { FeatureRoutes } from '@/app/featureRoutes'

/** Short links for places outside the app, such as a message or a ticket, that name only an id. */
export default {
  shell: [
    {
      path: '/pages/:id',
      lazy: async () => ({ Component: (await import('./ShortLink')).PageLink }),
    },
    {
      path: '/whiteboards/:id',
      lazy: async () => ({ Component: (await import('./ShortLink')).WhiteboardLink }),
    },
    {
      path: '/memory/:id',
      lazy: async () => ({ Component: (await import('./ShortLink')).MemoryLink }),
    },
  ],
} satisfies FeatureRoutes
