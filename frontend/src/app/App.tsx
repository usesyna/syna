import type { QueryClient } from '@tanstack/react-query'
import { lazy, Suspense } from 'react'
import { RouterProvider } from 'react-router/dom'
import { OpenInApp } from '@/features/app/OpenInApp'
import { inApp } from '@/lib/server'
import { Providers } from './providers'
import { router } from './router'

const AppGate = lazy(async () => ({ default: (await import('@/features/app/AppGate')).AppGate }))

export function App({ queryClient }: { queryClient: QueryClient }) {
  return (
    <Providers queryClient={queryClient}>
      {inApp ? (
        <Suspense>
          <AppGate>
            <RouterProvider router={router} />
          </AppGate>
        </Suspense>
      ) : (
        <>
          <RouterProvider router={router} />
          <OpenInApp />
        </>
      )}
    </Providers>
  )
}
