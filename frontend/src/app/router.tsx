import { createBrowserRouter } from 'react-router'
import type { RouteObject } from 'react-router'
import { LoginPage } from '@/features/auth/LoginPage'
import { HomePage } from '@/features/home/HomePage'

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

// Add new routes here: one entry per page, pages live in src/features/<feature>/.
export const routes: RouteObject[] = [
  { path: '/login', element: <LoginPage /> },
  { path: '/', element: <HomePage /> },
  ...devRoutes,
]

export const router = createBrowserRouter(routes)
