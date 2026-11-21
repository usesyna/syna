import { useQuery } from '@tanstack/react-query'
import { api, unwrap } from '@/api/client'
import type { Schemas } from '@/api/client'

export type Member = Schemas['MemberOut']
export type Invite = Schemas['InviteOut']

export const peopleKeys = {
  members: (workspaceId: string) => ['workspaces', workspaceId, 'members'] as const,
  invites: (workspaceId: string) => ['workspaces', workspaceId, 'invites'] as const,
}

export function useMembers(workspaceId: string, enabled = true) {
  return useQuery({
    queryKey: peopleKeys.members(workspaceId),
    queryFn: () =>
      unwrap(
        api.GET('/api/v1/workspaces/{workspace_id}/members', {
          params: { path: { workspace_id: workspaceId } },
        }),
      ),
    enabled,
    staleTime: 30_000,
  })
}

/** Pending invitations. Only owners and admins can list them. */
export function useInvites(workspaceId: string, enabled = true) {
  return useQuery({
    queryKey: peopleKeys.invites(workspaceId),
    queryFn: () =>
      unwrap(
        api.GET('/api/v1/workspaces/{workspace_id}/invites', {
          params: { path: { workspace_id: workspaceId } },
        }),
      ),
    enabled,
  })
}
