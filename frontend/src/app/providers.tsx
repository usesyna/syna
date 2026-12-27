import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import type { Query, QueryCache } from '@tanstack/react-query'
import { useEffect } from 'react'
import type { ReactNode } from 'react'
import { isApiError, onTwoStepRequired, onUnauthorized } from '@/api/client'
import { queryKeys, useInstance } from '@/api/hooks'
import { dropIdleDocuments } from '@/api/documentCache'
import { clearSessionData } from '@/api/session'
import { TooltipProvider } from '@/components/ui/Tooltip'
import { UploadsProvider } from '@/features/files/UploadsProvider'
import { applyFontPair } from '@/lib/fontPair'
import { isAway, mayShow, onBack, onForget, roundNow } from '@/lib/offline'
import { applyPalette } from '@/lib/palette'
import { inApp } from '@/lib/server'
import { ThemeProvider } from '@/lib/theme'
import { Toaster } from '@/lib/toast'

/** In the app, takes out of memory what may not be shown without the server: lib/offline.ts. */
function forgetReading(cache: QueryCache) {
  const rounds = new WeakMap<Query, number>()
  const old = (query: Query) =>
    query.state.data !== undefined &&
    !(query.queryKey.length === 1 && ['me', 'instance'].includes(`${query.queryKey[0]}`)) &&
    !mayShow(rounds.get(query))
  // What is on screen stays, as it may hold words that did not leave yet: it goes once left.
  const sweep = () => {
    for (const query of cache.findAll({ type: 'inactive', predicate: old })) {
      // One that follows another shows it meanwhile: it is emptied too.
      query.reset()
      cache.remove(query)
    }
  }
  cache.subscribe(({ type, query, ...event }) => {
    // In a moment: what takes its place on screen may show the same.
    if (type === 'observerRemoved' && isAway()) setTimeout(() => isAway() && sweep())
    const action = 'action' in event ? event.action : null
    if (type !== 'updated' || action?.type !== 'success') return
    // What is written over it by hand, as a change of one's own, confirms nothing of the rest.
    if (!action.manual || (!rounds.has(query) && !isAway())) rounds.set(query, roundNow())
  })
  onForget(() => {
    if (!isAway() || !mayShow(roundNow())) dropIdleDocuments()
    sweep()
  })
}

export function createQueryClient(): QueryClient {
  const client = new QueryClient({
    defaultOptions: {
      queries: {
        // Client errors will not fix themselves: only retry the server and the network.
        retry: (failureCount, error) =>
          // In the app without its server another try finds the same.
          !isAway() &&
          failureCount < 2 &&
          !(isApiError(error) && error.status >= 400 && error.status < 500),
        refetchOnWindowFocus: false,
        refetchIntervalInBackground: false,
        // In the app what was kept answers when there is no network.
        ...(inApp ? { networkMode: 'always' as const } : {}),
      },
      // Said at once, and not sent by surprise later: what may wait has a queue of its own.
      ...(inApp ? { mutations: { networkMode: 'always' as const } } : {}),
    },
  })
  if (inApp) forgetReading(client.getQueryCache())
  return client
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

  // The server is back, in the app: everything is read again. What is on screen stays while it
  // is, as a page may hold what was being typed, and goes if it may no longer be read.
  useEffect(
    () =>
      onBack(() => {
        void queryClient.invalidateQueries({ refetchType: 'none' })
        for (const query of queryClient.getQueryCache().findAll({ type: 'active' })) {
          const one = { queryKey: query.queryKey, exact: true }
          void queryClient.refetchQueries(one).then(() => {
            const { error, data } = query.state
            if (data !== undefined && isApiError(error) && [403, 404, 410].includes(error.status))
              void queryClient.resetQueries(one)
          })
        }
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
 * set the last ones. Public links and sites load their reader without fetching instance settings.
 */
function AppearanceSync() {
  const path = window.location.pathname
  const instance = useInstance({
    enabled: !path.startsWith('/share/') && !path.startsWith('/s/'),
  }).data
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
