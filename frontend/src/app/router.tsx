// First: in the half beside it cleans the address the router starts from.
import '@/lib/frame'
import { createBrowserRouter, matchRoutes } from 'react-router'
import type { RouteObject } from 'react-router'
import { ShellLayout } from '@/features/shell/ShellLayout'
import { NotFoundPage } from '@/features/shell/NotFoundPage'
import { BootSkeleton } from '@/components/BootSkeleton'
import { ListLoading } from '@/components/ListLoading'
import { LazyLoadError } from '@/components/LazyLoad'
import type { FeatureRoutes } from './featureRoutes'
import { RequireSignIn, RootRedirect } from './guards'

// Development-only pages for comparing the UI with design/reference. The
// import.meta.env.DEV guard removes them, and their code, from production builds.
const devRoutes: RouteObject[] = import.meta.env.DEV
  ? [
      {
        path: '/dev/components',
        lazy: async () => ({ Component: (await import('@/dev/ComponentsPage')).ComponentsPage }),
      },
      {
        path: '/dev/shell',
        lazy: async () => ({ Component: (await import('@/dev/shell/ShellPage')).ShellPage }),
      },
    ]
  : []

// Every src/features/<feature>/routes.tsx is picked up here: see FeatureRoutes.
const features = Object.values(
  import.meta.glob<FeatureRoutes>('../features/*/routes.tsx', { eager: true, import: 'default' }),
)

function collect(slot: keyof FeatureRoutes): RouteObject[] {
  return features.flatMap((feature) => feature[slot] ?? [])
}

function WorkspaceLoading() {
  return <ListLoading className="px-6" />
}

export const routes: RouteObject[] = [
  {
    // Shown while the code of the first page loads.
    HydrateFallback: BootSkeleton,
    children: [
      { path: '/', element: <RootRedirect /> },
      ...collect('public'),
      {
        id: 'signed-in',
        element: <RequireSignIn />,
        children: [
          {
            element: <ShellLayout preloadRoute={preloadRoute} />,
            children: [
              ...collect('shell'),
              {
                path: '/w/:workspace',
                HydrateFallback: WorkspaceLoading,
                children: [...collect('workspace'), { path: '*', element: <NotFoundPage /> }],
              },
            ],
          },
        ],
      },
      ...devRoutes,
      { path: '*', element: <NotFoundPage standalone /> },
    ],
  },
]

function recoverRouteImports(routes: RouteObject[]) {
  for (const route of routes) {
    const load = route.lazy
    if (typeof load === 'function') {
      route.lazy = async () => {
        try {
          return await load()
        } catch (error) {
          // Intent preloads also use this loader. Recovery waits until the route renders.
          return { Component: () => <LazyLoadError error={error} /> }
        }
      }
    }
    if (route.children) recoverRouteImports(route.children)
  }
}

recoverRouteImports(routes)

function preloadRoute(pathname: string) {
  for (const { route } of matchRoutes(routes, pathname) ?? []) {
    if (typeof route.lazy === 'function') void route.lazy().catch(() => {})
  }
}

export const router = createBrowserRouter(routes)
