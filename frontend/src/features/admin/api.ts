import {
  keepPreviousData,
  useInfiniteQuery,
  useMutation,
  useQuery,
  useQueryClient,
} from '@tanstack/react-query'
import { api, unwrap } from '@/api/client'
import type { Schemas } from '@/api/client'
import { queryKeys } from '@/api/hooks'

export type InstanceUser = Schemas['InstanceUser']
export type IdentityProvider = Schemas['IdentityProviderOut']
export type McpFeedback = Schemas['FeedbackOut']
export type FeedbackKind = Schemas['FeedbackKind']
export type InstanceSettings = Schemas['InstanceSettings']

export const adminKeys = {
  users: (limit: number) => ['instance', 'users', limit] as const,
  allUsers: ['instance', 'users'] as const,
  status: ['instance', 'status'] as const,
  usage: (days: number) => ['instance', 'usage', days] as const,
  providers: ['instance', 'identity-providers'] as const,
  settings: ['instance', 'settings'] as const,
  allFeedback: ['instance', 'mcp-feedback'] as const,
  feedback: (kind: FeedbackKind | undefined, done: boolean | undefined) =>
    ['instance', 'mcp-feedback', kind, done] as const,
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
    refetchInterval: 60_000,
  })
}

export function useInstanceUsage(days: number) {
  return useQuery({
    queryKey: adminKeys.usage(days),
    queryFn: () => unwrap(api.GET('/api/v1/instance/usage', { params: { query: { days } } })),
  })
}

export function useInstanceSettings() {
  return useQuery({
    queryKey: adminKeys.settings,
    queryFn: () => unwrap(api.GET('/api/v1/instance/settings')),
  })
}

/** Change some instance settings; what the instance tells everyone follows. */
export function useUpdateInstanceSettings() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (changes: Partial<InstanceSettings>) =>
      unwrap(api.PATCH('/api/v1/instance/settings', { body: changes })),
    onSuccess: async (settings) => {
      queryClient.setQueryData(adminKeys.settings, settings)
      await queryClient.invalidateQueries({ queryKey: queryKeys.instance })
    },
  })
}

export function useIdentityProviders() {
  return useQuery({
    queryKey: adminKeys.providers,
    queryFn: () => unwrap(api.GET('/api/v1/instance/identity-providers')),
  })
}

/** What agents reported with `give_feedback`; `kind` and `done` narrow the list. */
// Reports read at a time; the endpoint answers at most 200.
export const FEEDBACK_PAGE = 50

/** The reports, newest first, a page at a time. */
export function useMcpFeedback(kind: FeedbackKind | undefined, done: boolean | undefined) {
  return useInfiniteQuery({
    queryKey: adminKeys.feedback(kind, done),
    initialPageParam: 0,
    queryFn: ({ pageParam }) =>
      unwrap(
        api.GET('/api/v1/instance/mcp-feedback', {
          params: { query: { kind, done, limit: FEEDBACK_PAGE, offset: pageParam } },
        }),
      ),
    getNextPageParam: (last, pages) => {
      const loaded = pages.reduce((sum, page) => sum + page.items.length, 0)
      return loaded < last.total ? loaded : undefined
    },
    placeholderData: keepPreviousData,
  })
}
