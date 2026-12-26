import type { Schemas } from '@/api/client'
import type { Level, Project, Role } from '@/api/hooks'
import type { AccessMember } from '@/features/settings/api'

/*
 * Which projects somebody opens: every one open to the workspace plus some private ones, or
 * only the ones chosen for them. Pure, shared by the invite and by the panel of a person.
 */

/** `ends_on`: the last day of who was added until a date; an invite has none. */
export type Grant = Schemas['MemberProject']
export type ReachProject = Pick<
  Project,
  'id' | 'name' | 'slug' | 'icon' | 'visibility' | 'archived' | 'default_level_rank'
>

/** Both answers are kept, so going from one to the other and back loses nothing. */
export interface Reach {
  all: boolean
  /** With `all`: the private projects added to the open ones, and any role of their own. */
  plus: Grant[]
  /** Without `all`: the projects chosen, and nothing else. */
  only: Grant[]
}

export const isOpen = (project: Pick<ReachProject, 'visibility'>) =>
  project.visibility === 'workspace'

export const grantsOf = (reach: Reach): Grant[] => (reach.all ? reach.plus : reach.only)

/** The projects somebody opens, in the order of `projects`. */
export function seenBy<P extends ReachProject>(reach: Reach, projects: P[]): P[] {
  const added = new Set(grantsOf(reach).map((grant) => grant.project_id))
  return projects.filter((project) => (reach.all && isOpen(project)) || added.has(project.id))
}

/** Open projects first, then private ones; the archived last in each. */
export function inOrder<P extends ReachProject>(projects: P[]): P[] {
  const place = (project: P) => (isOpen(project) ? 0 : 2) + (project.archived ? 1 : 0)
  return [...projects].sort((a, b) => place(a) - place(b))
}

/** A new invite: every open project, or nothing until somebody chooses. */
export const NEW_REACH: Reach = { all: true, plus: [], only: [] }

/**
 * How it is now for a member. Moving to "only some" starts from what they see today, so that
 * nothing disappears before somebody unticks it. Going back to "all" drops the rows that only
 * said "sees this open project": private ones and roles of their own stay.
 */
export function reachOf(
  member: Pick<AccessMember, 'all_projects' | 'projects'>,
  projects: ReachProject[],
): Reach {
  const added: Grant[] = member.projects
    .filter((grant) => grant.added)
    .map((grant) => ({
      project_id: grant.project_id,
      role: projectRole(grant.own_role),
      // Kept, so that a project given back is not given for longer than it was.
      ...(grant.ends_on ? { ends_on: grant.ends_on } : null),
    }))
  const open = new Set(projects.filter(isOpen).map((project) => project.id))
  const plus = added.filter((grant) => grant.role || !open.has(grant.project_id))
  if (!member.all_projects) return { all: false, plus, only: added }
  const known = new Set(added.map((grant) => grant.project_id))
  const rest = [...open].filter((id) => !known.has(id))
  return {
    all: true,
    plus,
    only: [...added, ...rest.map((project_id) => ({ project_id, role: null }))],
  }
}

function projectRole(role: Role | null | undefined): Grant['role'] {
  return role === 'admin' || role === 'editor' || role === 'viewer' ? role : null
}

/** Ticks or unticks a project; ticked again, it has the role it had in `before`. */
export function toggled(reach: Reach, id: string, on: boolean, before: Reach): Reach {
  const key = reach.all ? 'plus' : 'only'
  const rest = reach[key].filter((grant) => grant.project_id !== id)
  if (!on) return { ...reach, [key]: rest }
  const had = [...before.only, ...before.plus].find((grant) => grant.project_id === id)
  return { ...reach, [key]: [...rest, had ?? { project_id: id, role: null }] }
}

export function sameReach(a: Reach, b: Reach): boolean {
  const key = (reach: Reach) =>
    grantsOf(reach)
      .map((grant) => `${grant.project_id}:${grant.role ?? ''}`)
      .sort()
      .join()
  return a.all === b.all && key(a) === key(b)
}

/** The projects where new things start above what somebody may read. */
export function aboveLimit<P extends ReachProject>(projects: P[], rank: number): P[] {
  return projects.filter((project) => project.default_level_rank > rank)
}

/** The highest level there is, for who reads everything. */
export const topRank = (levels: Level[]) => Math.max(0, ...levels.map((level) => level.rank))
