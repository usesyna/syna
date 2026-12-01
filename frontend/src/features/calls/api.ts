import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import type { TFunction } from 'i18next'
import { ApiError, api, unwrap } from '@/api/client'
import { errorMessage } from '@/api/errors'

export const meetingLinkKey = ['auth', 'me', 'meeting-link'] as const

export function startCall(conversationId: string, threadRootId?: string) {
  return unwrap(
    api.POST('/api/v1/conversations/{conversation_id}/calls', {
      params: { path: { conversation_id: conversationId } },
      body: { thread_root_id: threadRootId ?? null },
    }),
  )
}

export function useMeetingLink(enabled = true) {
  return useQuery({
    enabled,
    queryKey: meetingLinkKey,
    queryFn: () => unwrap(api.GET('/api/v1/auth/me/meeting-link')),
  })
}

/** Save the person's own link; with `workspaceId`, also checked against what it allows. */
export function useSaveMeetingLink() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: ({ url, workspaceId }: { url: string; workspaceId?: string }) =>
      unwrap(
        api.PUT('/api/v1/auth/me/meeting-link', {
          body: { url, workspace_id: workspaceId ?? null },
        }),
      ),
    onSuccess: (saved) => queryClient.setQueryData(meetingLinkKey, saved),
  })
}

export function useClearMeetingLink() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: () => unwrap(api.DELETE('/api/v1/auth/me/meeting-link')),
    onSuccess: () => queryClient.setQueryData(meetingLinkKey, { url: null, host: null }),
  })
}

export function isCode(error: unknown, code: string): error is ApiError {
  return error instanceof ApiError && error.code === code
}

/** What went wrong with a call or a meeting link, in the words of this feature. */
export function callError(error: unknown, t: TFunction<'calls'>): string {
  if (error instanceof ApiError) {
    const host = typeof error.params.host === 'string' ? error.params.host : ''
    const reason = error.params.reason
    switch (error.code) {
      case 'call.link_invalid':
        if (reason === 'not_https' || reason === 'malformed' || reason === 'too_long') {
          return t(`errors.${reason}`)
        }
        return t('errors.malformed')
      case 'call.host_not_allowed':
        return t('errors.hostNotAllowed', { host })
      case 'call.link_required':
        return t('errors.linkRequired')
      case 'call.off':
        return t('errors.off')
      case 'call.rate_limited':
        return t('errors.rateLimited')
      case 'call.google_required':
        return t('errors.googleRequired')
      case 'call.google_reconnect':
        return t('errors.googleReconnect')
      case 'call.google_failed':
        return t('errors.googleFailed')
      case 'call.google_not_allowed':
        return t('errors.googleNotAllowed')
    }
  }
  return errorMessage(error)
}
