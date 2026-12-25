import type { Role } from '@/api/hooks'
import type { AccessMember, AccessOverview, AccessProject } from './api'

/** A member counts only while both the membership and the account are active. */
export function isActive(member: AccessMember): boolean {
  return member.status === 'active' && member.account_active
}

/** The role a member has in a project, or null when they cannot open it. */
export function roleIn(member: AccessMember, projectId: string): Role | null {
  return member.projects.find((grant) => grant.project_id === projectId)?.role ?? null
}

export interface PersonAccess {
  member: AccessMember
  /** Projects they can open, with their role there. */
  reachable: { project: AccessProject; role: Role }[]
  /** Projects they cannot open. */
  unreachable: AccessProject[]
}

/** "What can this person see?" */
export function accessOfPerson(overview: AccessOverview, userId: string): PersonAccess | null {
  const member = overview.members.find((item) => item.user_id === userId)
  if (!member) return null
  const reachable: PersonAccess['reachable'] = []
  const unreachable: AccessProject[] = []
  for (const project of overview.projects) {
    const role = isActive(member) ? roleIn(member, project.id) : null
    if (role) reachable.push({ project, role })
    else unreachable.push(project)
  }
  return { member, reachable, unreachable }
}

export interface ProjectAudience {
  project: AccessProject
  /** People who can open it, highest clearance first. */
  readers: { member: AccessMember; role: Role }[]
  /** Members who cannot open it, including suspended ones. */
  others: AccessMember[]
}

/** "Who can see this project, up to which level?" */
export function audienceOfProject(
  overview: AccessOverview,
  projectId: string,
): ProjectAudience | null {
  const project = overview.projects.find((item) => item.id === projectId)
  if (!project) return null
  const readers: ProjectAudience['readers'] = []
  const others: AccessMember[] = []
  for (const member of overview.members) {
    const role = isActive(member) ? roleIn(member, projectId) : null
    if (role) readers.push({ member, role })
    else others.push(member)
  }
  readers.sort(
    (a, b) =>
      b.member.clearance_rank - a.member.clearance_rank ||
      a.member.name.localeCompare(b.member.name),
  )
  return { project, readers, others }
}

/**
 * Who gains or loses access when a project changes visibility. Opening a
 * private project lets in every active member, guests aside, who is not limited to some
 * projects; closing it keeps only the owners, the admins and the explicit
 * project members.
 */
export function visibilityChange(
  overview: AccessOverview,
  projectId: string,
  to: 'workspace' | 'private',
  explicitMembers: string[],
): { gain: AccessMember[]; lose: AccessMember[] } {
  const active = overview.members.filter(isActive)
  if (to === 'workspace') {
    return {
      gain: active.filter(
        (member) => member.role !== 'guest' && member.all_projects && !roleIn(member, projectId),
      ),
      lose: [],
    }
  }
  return {
    gain: [],
    lose: active.filter(
      (member) =>
        roleIn(member, projectId) !== null &&
        member.role !== 'owner' &&
        member.role !== 'admin' &&
        !explicitMembers.includes(member.user_id),
    ),
  }
}
