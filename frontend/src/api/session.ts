import { useMutation } from '@tanstack/react-query'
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
