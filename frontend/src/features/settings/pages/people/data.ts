import { useQueryClient } from '@tanstack/react-query'
import { useCallback, useMemo } from 'react'
import { api, unwrap } from '@/api/client'
import type { Schemas } from '@/api/client'
import { isAdminRole, queryKeys, useMe } from '@/api/hooks'
import type { Role } from '@/api/hooks'
import { peopleKeys, useMembers } from '@/features/people/api'
import type { Member } from '@/features/people/api'
import { groupsKey } from '@/features/people/groups'
import { isOpen, reachOf } from '@/features/people/reach'
import type { Grant, Reach } from '@/features/people/reach'
import { useReachProjects } from '@/features/people/words'
import { useCurrentWorkspace } from '@/features/shell/WorkspaceContext'
import { settingsKeys, useAccess } from '../../api'
import type { AccessGroup, AccessMember } from '../../api'

/** The part about groups and ends is known only to who manages the workspace. */
export type Access = Pick<AccessMember, 'all_projects' | 'projects'> &
  Partial<Omit<AccessMember, 'all_projects' | 'projects'>>

export interface Person {
  member: Member
  /** What they open; null for whom it is not for this reader to know. */
  access: Access | null
}

/** An account and a membership that both work. */
export const isIn = (member: Pick<Member, 'status' | 'account_active'>) =>
  member.status === 'active' && member.account_active

const NO_GROUPS: AccessGroup[] = []

export type MemberReach = Schemas['MemberReach']

/** A choice of projects not saved yet, and what the person reached when it began. */
export interface Draft {
  reach: Reach
  read: MemberReach
}

/** What the person reaches, as the server keeps it. */
export const reachRead = ({ access }: Person): MemberReach => ({
  all_projects: access?.all_projects ?? true,
  projects: (access?.projects ?? [])
    .filter((grant) => grant.added)
    .map((grant) => ({
      project_id: grant.project_id,
      role: grant.own_role as Grant['role'],
      ends_on: grant.ends_on,
    })),
})

/** The projects they open, by hand or through a group. */
export const openedBy = <P extends { id: string }>({ access }: Person, projects: P[]): P[] =>
  projects.filter((project) => access?.projects.some((grant) => grant.project_id === project.id))

export const firstName = (name: string) => name.split(' ')[0] || name

const ORDER: Record<Role, number> = { owner: 0, admin: 1, editor: 2, viewer: 2, guest: 3 }

/**
 * The people of the workspace, guests aside. Who manages it reads what everybody opens;
 * anybody else reads it only about themselves, from the projects they open.
 */
export function usePeople() {
  const workspace = useCurrentWorkspace()
  const manager = isAdminRole(workspace.role)
  const me = useMe().data?.user.id
  const members = useMembers(workspace.id)
  const access = useAccess(workspace.id, manager)
  const projects = useReachProjects(workspace.id)
  const failed = members.isError
    ? members
    : manager && access.isError
      ? access
      : projects.isError
        ? projects
        : null

  const people = useMemo<Person[] | undefined>(() => {
    if (!members.data || !projects.data || (manager && !access.data)) return undefined
    const known = new Map(access.data?.members.map((member) => [member.user_id, member]))
    const own = (member: Member): Access => ({
      all_projects: member.all_projects,
      projects: projects.data!.map((project) => ({
        project_id: project.id,
        role: project.role,
        added: !member.all_projects || !isOpen(project),
        own_role: project.role === member.role ? null : project.role,
        added_by: null,
        ends_on: null,
        group_ids: [],
      })),
    })
    return members.data
      .filter((member) => member.role !== 'guest')
      .sort((a, b) => ORDER[a.role] - ORDER[b.role] || a.name.localeCompare(b.name))
      .map((member) => ({
        member,
        access: manager
          ? (known.get(member.user_id) ?? null)
          : member.user_id === me
            ? own(member)
            : null,
      }))
  }, [members.data, projects.data, access.data, manager, me])

  return {
    workspace,
    manager,
    me,
    people,
    projects: projects.data,
    groups: access.data?.groups ?? NO_GROUPS,
    failed,
  }
}

/** The answers of a person as the choice of projects shows them. */
export function personReach(person: Person, projects: Parameters<typeof reachOf>[1]): Reach {
  return reachOf(person.access ?? { all_projects: true, projects: [] }, projects)
}

/** Reads again who is here and what they open, wherever it is on screen. */
export function useRefreshPeople() {
  const workspace = useCurrentWorkspace()
  const me = useMe().data?.user.id
  const queryClient = useQueryClient()
  return useCallback(
    (userId?: string, projectId?: string) =>
      Promise.all([
        queryClient.invalidateQueries({ queryKey: peopleKeys.members(workspace.id) }),
        queryClient.invalidateQueries({ queryKey: settingsKeys.access(workspace.id) }),
        queryClient.invalidateQueries({ queryKey: groupsKey(workspace.id) }),
        projectId
          ? queryClient.invalidateQueries({ queryKey: settingsKeys.projectMembers(projectId) })
          : null,
        userId === me ? queryClient.invalidateQueries({ queryKey: queryKeys.me }) : null,
      ]),
    [queryClient, workspace.id, me],
  )
}

export function useUpdateMember(userId: string) {
  const workspace = useCurrentWorkspace()
  const refresh = useRefreshPeople()
  return async (body: Schemas['MemberUpdate']) => {
    try {
      await unwrap(
        api.PATCH('/api/v1/workspaces/{workspace_id}/members/{user_id}', {
          params: { path: { workspace_id: workspace.id, user_id: userId } },
          body,
        }),
      )
    } finally {
      // Refused too: what is on screen may be what is no longer true.
      await refresh(userId)
    }
  }
}

/** One request holds both, so that nobody is left with everything or nothing in between. */
export const reachBody = (reach: Reach): { all_projects: boolean; projects: Grant[] } => ({
  all_projects: reach.all,
  projects: reach.all ? reach.plus : reach.only,
})
