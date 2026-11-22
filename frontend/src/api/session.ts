import { useMutation } from '@tanstack/react-query'
import type { QueryClient } from '@tanstack/react-query'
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
      await unwrap(api.POST('/api/v1/auth/logout'))
      window.location.replace(to)
    },
  })
}

/** A new sign-in can reuse this tab, but none of the previous account's data. */
export function clearSessionData(client: QueryClient) {
  dropIdleDocuments()
  client.setQueryData(queryKeys.me, null)
  client.removeQueries({
    predicate: ({ queryKey: [domain] }) => domain !== 'me' && domain !== 'instance',
  })
}
