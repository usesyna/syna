import { useQuery } from '@tanstack/react-query'
import { api, unwrap } from '@/api/client'
import type { Schemas } from '@/api/client'

export type InstanceUser = Schemas['InstanceUser']
export type IdentityProvider = Schemas['IdentityProviderOut']

export const adminKeys = {
  users: (limit: number) => ['instance', 'users', limit] as const,
  allUsers: ['instance', 'users'] as const,
  status: ['instance', 'status'] as const,
  usage: (days: number) => ['instance', 'usage', days] as const,
  providers: ['instance', 'identity-providers'] as const,
}

export function useInstanceUsers(limit: number) {
  return useQuery({
    queryKey: adminKeys.users(limit),
    queryFn: () => unwrap(api.GET('/api/v1/instance/users', { params: { query: { limit } } })),
  })
}

export function useInstanceStatus() {
  return useQuery({
    queryKey: adminKeys.status,
    queryFn: () => unwrap(api.GET('/api/v1/instance/status')),
    // An operator keeps this page open: keep it current.
    refetchInterval: 30_000,
  })
}

export function useInstanceUsage(days: number) {
  return useQuery({
    queryKey: adminKeys.usage(days),
    queryFn: () => unwrap(api.GET('/api/v1/instance/usage', { params: { query: { days } } })),
  })
}

export function useIdentityProviders() {
  return useQuery({
    queryKey: adminKeys.providers,
    queryFn: () => unwrap(api.GET('/api/v1/instance/identity-providers')),
  })
}
