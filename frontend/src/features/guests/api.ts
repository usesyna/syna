import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api, unwrap } from '@/api/client'
import { recordSnapshot } from '@/api/realtimeSnapshot'
import type { Schemas } from '@/api/client'
import { conversationKeys } from '@/features/conversations/api'

export type GuestInvites = Schemas['InviteBulkResult']
export type ConversionPreview = Schemas['GuestConversionPreview']

/** Splits what was typed into addresses: one per line or separated by commas, no repeats. */
export function parseEmails(text: string): string[] {
  const found = text
    .split(/[\s,;]+/)
    .map((item) => item.trim().toLowerCase())
    .filter(Boolean)
  return [...new Set(found)]
}

/** Invites people as guests of one channel. Each link is in the answer, once. */
export function useInviteGuests(workspaceId: string, conversationId: string) {
  return useMutation({
    /** `confirmHistory`: for a group, where the guests read everything already said. */
    mutationFn: ({ emails, confirmHistory }: { emails: string[]; confirmHistory?: boolean }) =>
      unwrap(
        api.POST('/api/v1/workspaces/{workspace_id}/guests', {
          params: { path: { workspace_id: workspaceId } },
          body: {
            emails,
            conversation_ids: [conversationId],
            confirm_history: confirmHistory ?? false,
          },
        }),
      ),
  })
}

/** What a guest would read as a member with this role and clearance. */
export function useConversionPreview(
  workspaceId: string,
  userId: string,
  role: 'admin' | 'editor' | 'viewer',
  clearance: number | null,
) {
  return useQuery({
    queryKey: ['guests', 'conversion', workspaceId, userId, role, clearance],
    queryFn: () =>
      unwrap(
        api.GET('/api/v1/workspaces/{workspace_id}/guests/{user_id}/conversion', {
          params: {
            path: { workspace_id: workspaceId, user_id: userId },
            query: { role, clearance_rank: clearance! },
          },
        }),
      ),
    enabled: clearance !== null,
  })
}

export function useConvertGuest(workspaceId: string, userId: string) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (body: { role: 'admin' | 'editor' | 'viewer'; clearance_rank: number }) =>
      unwrap(
        api.POST('/api/v1/workspaces/{workspace_id}/guests/{user_id}/conversion', {
          params: { path: { workspace_id: workspaceId, user_id: userId } },
          body: { ...body, confirm: true },
        }),
      ),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['messaging', 'people', workspaceId] })
      void queryClient.invalidateQueries({ queryKey: conversationKeys.all })
    },
  })
}

export type Contact = Schemas['Contact']

/** The people a guest shares a conversation with: the only people of the workspace they see. */
export function useContacts(workspaceId: string | undefined) {
  return useQuery({
    queryKey: ['guests', 'contacts', workspaceId ?? ''],
    queryFn: (context) =>
      unwrap(
        api.GET('/api/v1/workspaces/{workspace_id}/contacts', {
          params: { path: { workspace_id: workspaceId! } },
        }),
        recordSnapshot(context),
      ),
    enabled: Boolean(workspaceId),
    staleTime: 5 * 60_000,
  })
}
