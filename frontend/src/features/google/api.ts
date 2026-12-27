import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { appWindow } from '@/lib/frame'
import { inApp, openInBrowser } from '@/lib/server'
import { api, unwrap } from '@/api/client'
import type { Schemas } from '@/api/client'

export type GoogleAccount = Schemas['GoogleAccountOut']
/** What the access is for: Google Meet calls, reading the calendar. */
export type GoogleFeature = NonNullable<Schemas['GoogleConnectIn']['features']>[number]

export const googleAccountKey = ['auth', 'me', 'google'] as const

const DISCONNECTED: GoogleAccount = {
  connected: false,
  email: null,
  scopes: [],
  meet: false,
  calendar: false,
  connected_at: null,
}

export function useGoogleAccount(enabled = true) {
  return useQuery({
    enabled,
    queryKey: googleAccountKey,
    queryFn: () => unwrap(api.GET('/api/v1/google/account')),
  })
}

/** Stops using the account and revokes the access at Google: `revocation` says how that went. */
export function useDisconnectGoogle() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: () => unwrap(api.DELETE('/api/v1/google/account')),
    onSuccess: () => queryClient.setQueryData(googleAccountKey, DISCONNECTED),
  })
}

/**
 * Starts connecting a Google account: the server keeps the attempt, and the browser leaves
 * for Google's consent page, coming back to `next`. Without `features` it is for Google Meet;
 * what the account already allows is always kept.
 */
export function useConnectGoogle() {
  return useMutation({
    mutationFn: async ({ next, features }: { next: string | null; features?: GoogleFeature[] }) => {
      // Google comes back to the address of the server: from the app it is done in the browser.
      if (inApp) return openInBrowser(next ?? '/')
      const { url } = await unwrap(
        api.POST('/api/v1/google/connect', { body: features ? { next, features } : { next } }),
      )
      appWindow().location.assign(url)
    },
  })
}
