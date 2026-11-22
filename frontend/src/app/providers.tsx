import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { useEffect } from 'react'
import type { ReactNode } from 'react'
import { isApiError, onTwoStepRequired, onUnauthorized } from '@/api/client'
import { queryKeys, useInstance } from '@/api/hooks'
import { clearSessionData } from '@/api/session'
import { TooltipProvider } from '@/components/ui/Tooltip'
import { UploadsProvider } from '@/features/files/UploadsProvider'
import { applyFontPair } from '@/lib/fontPair'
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
        refetchIntervalInBackground: false,
      },
    },
  })
}

export function Providers({
  children,
  queryClient,
}: {
  children: ReactNode
  queryClient: QueryClient
}) {
  // An expired session clears the current user; the signed-in layout then
  // sends the person to sign in and back here afterwards.
  useEffect(
    () =>
      onUnauthorized(() => {
        if (queryClient.getQueryData(queryKeys.me)) clearSessionData(queryClient)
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
        <AppearanceSync />
        <TooltipProvider delayDuration={400} skipDelayDuration={200}>
          <Toaster>
            <UploadsProvider>{children}</UploadsProvider>
          </Toaster>
        </TooltipProvider>
      </QueryClientProvider>
    </ThemeProvider>
  )
}

/**
 * Follows the palette and font pair of the instance; the inline script of index.html already
 * set the last ones. A public page (/share/...) asks nothing but the public endpoints, so it
 * does not ask for them: the page it reads carries them (see PublicPage).
 */
function AppearanceSync() {
  const instance = useInstance({ enabled: !window.location.pathname.startsWith('/share/') }).data
  const palette = instance?.palette
  const fontPair = instance?.font_pair
  useEffect(() => {
    if (palette) applyPalette(palette)
  }, [palette])
  useEffect(() => {
    if (fontPair) applyFontPair(fontPair)
  }, [fontPair])
  return null
}
