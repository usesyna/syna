import { useQuery } from '@tanstack/react-query'
import { useCallback } from 'react'
import { useTranslation } from 'react-i18next'
import { rememberSignedInAccount } from './accountHistory'
import { api, isApiError, unwrap } from './client'
import type { Schemas } from './client'

export type Me = Schemas['Me'] & { realtimeCursor?: string | null }
export type User = Schemas['UserOut']
export type Workspace = Schemas['WorkspaceOut']
export type Project = Schemas['ProjectOut']
export type Level = Schemas['LevelOut']
export type Role = Schemas['Role']
export type InstanceInfo = Schemas['InstanceInfo']

/** Query keys shared across features. Invalidate them after a change. */
export const queryKeys = {
  instance: ['instance'] as const,
  me: ['me'] as const,
  projects: (workspaceId: string) => ['workspaces', workspaceId, 'projects'] as const,
  levels: (workspaceId: string) => ['workspaces', workspaceId, 'levels'] as const,
}

/** What the instance offers, and whether first-time setup is still pending. */
export const instanceQuery = {
  queryKey: queryKeys.instance,
  queryFn: () => unwrap(api.GET('/api/v1/instance')),
  staleTime: 60_000,
}

export function useInstance({ enabled = true }: { enabled?: boolean } = {}) {
  return useQuery({ ...instanceQuery, enabled })
}

export function hasCapability(instance: InstanceInfo | undefined, capability: string): boolean {
  return instance?.capabilities.includes(capability) ?? false
}

/** The signed-in user and their workspaces; `null` when nobody is signed in. */
/** The current user, or null when signed out. Shared so that every observer of the key can fetch it. */
export const meQuery = {
  queryKey: queryKeys.me,
  queryFn: async (): Promise<Me | null> => {
    try {
      const request = api.GET('/api/v1/auth/me')
      const me = await unwrap(request)
      const { response } = await request
      rememberSignedInAccount(me.user.id)
      return { ...me, realtimeCursor: response.headers.get('Syna-Realtime-Cursor') }
    } catch (error) {
      if (isApiError(error, 401)) return null
      throw error
    }
  },
  staleTime: 30_000,
}

export function useMe() {
  return useQuery(meQuery)
}

/** Workspaces of the signed-in user, oldest first. The personal one comes first in practice. */
export function useWorkspaces(): Workspace[] {
  return useMe().data?.workspaces ?? []
}

export function personalWorkspace(workspaces: Workspace[]): Workspace | undefined {
  return workspaces.find((workspace) => workspace.kind === 'personal')
}

/**
 * Whether the person reads this workspace's projects, levels, bots and sources: every member
 * does, a guest only takes part in the conversations they were added to.
 */
export function useReadsWorkspace(workspaceId: string | undefined): boolean {
  const workspace = useWorkspaces().find((item) => item.id === workspaceId)
  return Boolean(workspaceId) && workspace?.role !== 'guest'
}

/** Whether the person is a member of some workspace: an account that is only a guest has no captures. */
export function useMemberSomewhere(): boolean {
  const workspaces = useWorkspaces()
  return workspaces.length === 0 || workspaces.some((item) => item.role !== 'guest')
}

/** The name every workspace's first project is created with. */
const DEFAULT_PROJECT_NAME = 'General'

export function projectQuery(workspaceId: string) {
  return {
    queryKey: queryKeys.projects(workspaceId),
    staleTime: 30_000,
    queryFn: () =>
      unwrap(
        api.GET('/api/v1/workspaces/{workspace_id}/projects', {
          params: { path: { workspace_id: workspaceId } },
        }),
      ),
  }
}

export function useProjectNames<T extends Pick<Project, 'name' | 'is_default'> = Project>() {
  const { t } = useTranslation('projects')
  return useCallback(
    (projects: T[]) =>
      projects.map((project) =>
        project.is_default && project.name === DEFAULT_PROJECT_NAME
          ? { ...project, name: t('defaultName') }
          : project,
      ),
    [t],
  )
}

export function useProjects(workspaceId: string | undefined) {
  return useQuery({
    ...projectQuery(workspaceId ?? ''),
    select: useProjectNames(),
    enabled: useReadsWorkspace(workspaceId),
  })
}

/** The "General" project every workspace starts with. */
export function useDefaultProject(workspaceId: string | undefined): Project | undefined {
  return useProjects(workspaceId).data?.find((project) => project.is_default)
}

/** Confidentiality levels of a workspace, lowest rank first. */
export function useLevels(workspaceId: string | undefined) {
  return useQuery({
    queryKey: queryKeys.levels(workspaceId ?? ''),
    queryFn: async () => {
      const levels = await unwrap(
        api.GET('/api/v1/workspaces/{workspace_id}/levels', {
          params: { path: { workspace_id: workspaceId! } },
        }),
      )
      return [...levels].sort((a, b) => a.rank - b.rank)
    },
    enabled: useReadsWorkspace(workspaceId),
    staleTime: 60_000,
  })
}

export function isAdminRole(role: Role | undefined): boolean {
  return role === 'owner' || role === 'admin'
}

export type Duty = Schemas['Duty']
export type Action = Schemas['Action']

/** Whether this person looks after a part of the workspace; who manages it does all of them. */
export function hasDuty(
  workspace: Pick<Workspace, 'role'> & Partial<Pick<Workspace, 'duties'>>,
  duty: Duty,
): boolean {
  return isAdminRole(workspace.role) || Boolean(workspace.duties?.includes(duty))
}

const ROLES: Role[] = ['guest', 'viewer', 'editor', 'admin', 'owner']

/** What each action took before a workspace chose who may: a server of then says no more. */
const NEEDED_BEFORE: Record<Exclude<Action, 'guests'>, Role> = {
  create_projects: 'admin',
  public_links: 'editor',
  export: 'guest',
  personal_sources: 'editor',
  connect_apps: 'guest',
  create_agents: 'admin',
}

function neededBefore(action: Action, guests: Workspace['guests'] | undefined): Role | null {
  if (action !== 'guests') return NEEDED_BEFORE[action]
  if (guests === 'managers') return 'viewer'
  return guests === 'admins' ? 'admin' : null
}

/** Whether the workspace lets this person do something, with `role` where they would do it. */
export function mayDo(
  workspace: Pick<Workspace, 'role'> & Partial<Pick<Workspace, 'role_needed' | 'guests'>>,
  action: Action,
  role: Role = workspace.role,
): boolean {
  const needed = workspace.role_needed
    ? workspace.role_needed[action]
    : neededBefore(action, workspace.guests)
  // Who manages the workspace manages every project too.
  const most = Math.max(ROLES.indexOf(role), ROLES.indexOf(workspace.role))
  return Boolean(needed) && most >= ROLES.indexOf(needed!)
}
