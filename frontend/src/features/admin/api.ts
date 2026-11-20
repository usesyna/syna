import { keepPreviousData, useQuery } from '@tanstack/react-query'
import { api, unwrap } from '@/api/client'
import type { Schemas } from '@/api/client'

export type InstanceUser = Schemas['InstanceUser']
export type IdentityProvider = Schemas['IdentityProviderOut']
export type McpFeedback = Schemas['FeedbackOut']
export type FeedbackKind = Schemas['FeedbackKind']

export const adminKeys = {
  users: (limit: number) => ['instance', 'users', limit] as const,
  allUsers: ['instance', 'users'] as const,
  status: ['instance', 'status'] as const,
  usage: (days: number) => ['instance', 'usage', days] as const,
  providers: ['instance', 'identity-providers'] as const,
  allFeedback: ['instance', 'mcp-feedback'] as const,
  feedback: (kind: FeedbackKind | undefined, done: boolean | undefined, limit: number) =>
    ['instance', 'mcp-feedback', kind, done, limit] as const,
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

/** What agents reported with `give_feedback`; `kind` and `done` narrow the list. */
export function useMcpFeedback(
  kind: FeedbackKind | undefined,
  done: boolean | undefined,
  limit: number,
) {
  return useQuery({
    queryKey: adminKeys.feedback(kind, done, limit),
    queryFn: () =>
      unwrap(
        api.GET('/api/v1/instance/mcp-feedback', { params: { query: { kind, done, limit } } }),
      ),
    placeholderData: keepPreviousData,
  })
}
