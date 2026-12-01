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

/** Revokes the access at Google and forgets it. */
export function useDisconnectGoogle() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: () => unwrap(api.DELETE('/api/v1/google/account')),
    onSuccess: () => queryClient.setQueryData(googleAccountKey, DISCONNECTED),
  })
}
