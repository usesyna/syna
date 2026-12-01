import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api, unwrap } from '@/api/client'
import type { Schemas } from '@/api/client'

export type GoogleAccount = Schemas['GoogleAccountOut']

export const googleAccountKey = ['auth', 'me', 'google'] as const

const DISCONNECTED: GoogleAccount = {
  connected: false,
  email: null,
  scopes: [],
  meet: false,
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
 * for Google's consent page, coming back to `next`.
 */
export function useConnectGoogle() {
  return useMutation({
    mutationFn: (next: string | null) =>
      unwrap(api.POST('/api/v1/google/connect', { body: { next } })),
    onSuccess: ({ url }) => window.location.assign(url),
  })
}
