import { useMutation } from '@tanstack/react-query'
import type { QueryClient } from '@tanstack/react-query'
import { appWindow } from '@/lib/frame'
import { appServer, servers } from '@/lib/server'
import { dropIdleDocuments } from './documentCache'
import { queryKeys } from './hooks'
import { api, unwrap } from './client'

/**
 * Ends the browser session, then reloads the app at `to`. The reload drops
 * everything cached for the previous account.
 */
export function useSignOut() {
  return useMutation({
    mutationFn: async (to: string) => {
      // The app forgets the server, then shows the ones that are left.
      if (appServer) return servers().remove({ id: appServer.id })
      await unwrap(api.POST('/api/v1/auth/logout'))
      appWindow().location.replace(to)
    },
  })
}

// What features keep outside the query cache for a session, dropped with it.
const clearers = new Set<() => void>()

/** Runs `clear` each time the data of a session is dropped from the tab. */
export function onSessionCleared(clear: () => void): () => void {
  clearers.add(clear)
  return () => clearers.delete(clear)
}

/** A new sign-in can reuse this tab, but none of the previous account's data. */
export function clearSessionData(client: QueryClient) {
  clearReadData(client, true)
}

/** What was read, wherever the page has it. */
export function clearReadData(client: QueryClient, signedOut = false) {
  dropIdleDocuments()
  for (const clear of clearers) clear()
  if (signedOut) client.setQueryData(queryKeys.me, null)
  // Only the account itself and the instance stay: what is kept under the
  // account, like what Syna remembers about the person, goes with it.
  client.removeQueries({
    predicate: ({ queryKey }) =>
      queryKey[0] !== 'instance' && !(queryKey[0] === 'me' && queryKey.length === 1),
  })
}
