import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api, unwrap } from '@/api/client'
import type { Schemas } from '@/api/client'
import { isGuest } from '@/features/guests/access'
import { useCurrentWorkspace } from '@/features/shell/WorkspaceContext'

export type MentionGroup = Schemas['MentionGroupOut']

const groupsKey = (workspaceId: string) => ['messaging', 'mention-groups', workspaceId] as const

/** The groups to mention in the current workspace, by name. Guests see none. */
export function useMentionGroups() {
  const workspace = useCurrentWorkspace()
  return useQuery({
    queryKey: groupsKey(workspace.id),
    queryFn: () =>
      unwrap(
        api.GET('/api/v1/workspaces/{workspace_id}/mention-groups', {
          params: { path: { workspace_id: workspace.id } },
        }),
      ),
    enabled: !isGuest(workspace),
    staleTime: 60_000,
  })
}

export function useSaveMentionGroup(workspaceId: string, groupId: string | null) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (body: Schemas['MentionGroupUpdate']) =>
      unwrap(
        groupId
          ? api.PUT('/api/v1/workspaces/{workspace_id}/mention-groups/{group_id}', {
              params: { path: { workspace_id: workspaceId, group_id: groupId } },
              body,
            })
          : api.POST('/api/v1/workspaces/{workspace_id}/mention-groups', {
              params: { path: { workspace_id: workspaceId } },
              body,
            }),
      ),
    // Refused too: the group may have changed meanwhile.
    onSettled: () => queryClient.invalidateQueries({ queryKey: groupsKey(workspaceId) }),
  })
}

export function useDeleteMentionGroup(workspaceId: string) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (groupId: string) =>
      unwrap(
        api.DELETE('/api/v1/workspaces/{workspace_id}/mention-groups/{group_id}', {
          params: { path: { workspace_id: workspaceId, group_id: groupId } },
        }),
      ),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: groupsKey(workspaceId) }),
  })
}
