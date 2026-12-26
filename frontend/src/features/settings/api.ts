import { useQuery } from '@tanstack/react-query'
import { api, unwrap } from '@/api/client'
import type { Schemas } from '@/api/client'

export type AccessOverview = Schemas['AccessOverview']
export type AccessGroup = Schemas['AccessGroup']
export type AccessMember = Schemas['AccessMember']
export type AccessProject = Schemas['AccessProject']
export type ModelSlot = Schemas['ModelSlotOut']
export type ProjectMember = Schemas['ProjectMemberOut']
export type UsageReport = Schemas['WorkspaceUsageReport']
export type WorkspaceSettings = Schemas['WorkspaceSettings']
export type WorkspaceRules = Schemas['WorkspaceRules']

export const settingsKeys = {
  settings: (workspaceId: string) => ['workspaces', workspaceId, 'settings'] as const,
  rules: (workspaceId: string) => ['workspaces', workspaceId, 'rules'] as const,
  whoKnows: (workspaceId: string) => ['workspaces', workspaceId, 'who-knows', 'me'] as const,
  models: (workspaceId: string) => ['workspaces', workspaceId, 'models'] as const,
  usage: (workspaceId: string, days: number) => ['workspaces', workspaceId, 'usage', days] as const,
  access: (workspaceId: string) => ['workspaces', workspaceId, 'access'] as const,
  projectMembers: (projectId: string) => ['projects', projectId, 'members'] as const,
}

/** Only who manages the workspace reads its settings; see `useWorkspaceRules` for the others. */
export function useWorkspaceSettings(workspaceId: string, enabled = true) {
  return useQuery({
    enabled,
    queryKey: settingsKeys.settings(workspaceId),
    queryFn: () =>
      unwrap(
        api.GET('/api/v1/workspaces/{workspace_id}/settings', {
          params: { path: { workspace_id: workspaceId } },
        }),
      ),
  })
}

/** The settings that apply to the members, which every member reads; never for a guest. */
export function useWorkspaceRules(workspaceId: string, enabled = true) {
  return useQuery({
    enabled,
    queryKey: settingsKeys.rules(workspaceId),
    queryFn: () =>
      unwrap(
        api.GET('/api/v1/workspaces/{workspace_id}/rules', {
          params: { path: { workspace_id: workspaceId } },
        }),
      ),
  })
}

/** Whether the caller may be suggested to colleagues, and what to ask them about. */
export function useWhoKnowsChoice(workspaceId: string) {
  return useQuery({
    queryKey: settingsKeys.whoKnows(workspaceId),
    queryFn: () =>
      unwrap(
        api.GET('/api/v1/workspaces/{workspace_id}/who-knows/me', {
          params: { path: { workspace_id: workspaceId } },
        }),
      ),
  })
}

export function useModels(workspaceId: string, enabled = true) {
  return useQuery({
    enabled,
    queryKey: settingsKeys.models(workspaceId),
    queryFn: () =>
      unwrap(
        api.GET('/api/v1/workspaces/{workspace_id}/models', {
          params: { path: { workspace_id: workspaceId } },
        }),
      ),
  })
}

export function useUsage(workspaceId: string, days: number) {
  return useQuery({
    queryKey: settingsKeys.usage(workspaceId, days),
    queryFn: () =>
      unwrap(
        api.GET('/api/v1/workspaces/{workspace_id}/usage', {
          params: { path: { workspace_id: workspaceId }, query: { days } },
        }),
      ),
  })
}

/** Who reaches what. Only owners and admins can read it. */
export function useAccess(workspaceId: string, enabled = true) {
  return useQuery({
    queryKey: settingsKeys.access(workspaceId),
    queryFn: () =>
      unwrap(
        api.GET('/api/v1/workspaces/{workspace_id}/access', {
          params: { path: { workspace_id: workspaceId } },
        }),
      ),
    enabled,
  })
}

export function useProjectMembers(projectId: string | undefined) {
  return useQuery({
    queryKey: settingsKeys.projectMembers(projectId ?? ''),
    queryFn: () =>
      unwrap(
        api.GET('/api/v1/projects/{project_id}/members', {
          params: { path: { project_id: projectId! } },
        }),
      ),
    enabled: Boolean(projectId),
  })
}
