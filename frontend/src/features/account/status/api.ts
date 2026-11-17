import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import type { QueryClient } from '@tanstack/react-query'
import { api, unwrap } from '@/api/client'
import type { Schemas } from '@/api/client'
import { settingsKeys } from '@/features/notifications/api'
import type { Settings } from '@/features/notifications/api'

export type MyStatus = Schemas['MyStatus']
export type UserStatus = Schemas['StatusOut']
export type StatusChange = Schemas['StatusUpdate']

export const statusKeys = {
  mine: ['account', 'status'] as const,
}

/** What the person shows the people who see them: status, away, notifications paused. */
export function useMyStatus(enabled = true) {
  return useQuery({
    queryKey: statusKeys.mine,
    queryFn: () => unwrap(api.GET('/api/v1/auth/me/status')),
    enabled,
    staleTime: 60_000,
  })
}

/** The person's own status changed elsewhere (another tab, a pause from the settings). */
export function refreshMyStatus(queryClient: QueryClient) {
  void queryClient.invalidateQueries({ queryKey: statusKeys.mine })
}

function useStatusMutation<T>(request: (input: T) => Promise<MyStatus>) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: request,
    onSuccess: (shown) => {
      queryClient.setQueryData(statusKeys.mine, shown)
      void queryClient.invalidateQueries({ queryKey: ['messaging', 'presence'] })
    },
  })
}

export function useSetStatus() {
  return useStatusMutation((body: StatusChange) =>
    unwrap(api.PUT('/api/v1/auth/me/status', { body })),
  )
}

export function useClearStatus() {
  return useStatusMutation(() => unwrap(api.DELETE('/api/v1/auth/me/status')))
}

export function useSetAway() {
  return useStatusMutation((away: boolean) =>
    unwrap(api.PUT('/api/v1/auth/me/away', { body: { away } })),
  )
}

/** Pauses notifications until a moment, or resumes them with null. */
export function usePauseNotifications() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (until: Date | null) =>
      unwrap(
        api.PATCH('/api/v1/notifications/settings', {
          body: { paused_until: until ? until.toISOString() : null },
        }),
      ),
    onSuccess: (settings: Settings) => {
      queryClient.setQueryData(settingsKeys.settings, settings)
      queryClient.setQueryData<MyStatus>(statusKeys.mine, (shown) =>
        shown
          ? { ...shown, notifications_paused_until: activeUntil(settings.paused_until) }
          : shown,
      )
      void queryClient.invalidateQueries({ queryKey: statusKeys.mine })
    },
  })
}

/** A moment still ahead, or null once it has passed. */
export function activeUntil(value: string | null | undefined, now = Date.now()): string | null {
  return value && Date.parse(value) > now ? value : null
}
