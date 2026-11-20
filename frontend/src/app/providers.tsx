import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { useEffect, useState } from 'react'
import type { ReactNode } from 'react'
import { isApiError, onTwoStepRequired, onUnauthorized } from '@/api/client'
import { queryKeys, useInstance } from '@/api/hooks'
import { TooltipProvider } from '@/components/ui/Tooltip'
import { UploadsProvider } from '@/features/files/UploadsProvider'
import { applyPalette } from '@/lib/palette'
import { ThemeProvider } from '@/lib/theme'
import { Toaster } from '@/lib/toast'

export function createQueryClient(): QueryClient {
  return new QueryClient({
    defaultOptions: {
      queries: {
        // Client errors will not fix themselves: only retry the server and the network.
        retry: (failureCount, error) =>
          failureCount < 2 && !(isApiError(error) && error.status >= 400 && error.status < 500),
        refetchOnWindowFocus: false,
      },
    },
  })
}

export function Providers({ children }: { children: ReactNode }) {
  const [queryClient] = useState(createQueryClient)

  // An expired session clears the current user; the signed-in layout then
  // sends the person to sign in and back here afterwards.
  useEffect(
    () =>
      onUnauthorized(() => {
        if (queryClient.getQueryData(queryKeys.me)) queryClient.setQueryData(queryKeys.me, null)
      }),
    [queryClient],
  )

  // A workspace that began requiring two-step verification: reload who can reach what,
  // so the shell explains it instead of every request failing.
  useEffect(() => {
    let last = 0
    return onTwoStepRequired(() => {
      if (Date.now() - last < 5000) return
      last = Date.now()
      void queryClient.invalidateQueries({ queryKey: queryKeys.me })
    })
  }, [queryClient])

  return (
    <ThemeProvider>
      <QueryClientProvider client={queryClient}>
        <PaletteSync />
        <TooltipProvider delayDuration={400} skipDelayDuration={200}>
          <Toaster>
            <UploadsProvider>{children}</UploadsProvider>
          </Toaster>
        </TooltipProvider>
      </QueryClientProvider>
    </ThemeProvider>
  )
}

/** Follows the palette of the instance; the inline script of index.html already set the last one. */
function PaletteSync() {
  const palette = useInstance().data?.palette
  useEffect(() => {
    if (palette) applyPalette(palette)
  }, [palette])
  return null
}
