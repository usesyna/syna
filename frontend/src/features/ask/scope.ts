/**
 * Where a question is asked or a search looks: every workspace the person reads, one of
 * them, or one project of one of them. Search and Ask Syna share it, and its picker.
 */
import { useQueries } from '@tanstack/react-query'
import type { UseQueryResult } from '@tanstack/react-query'
import { createContext, useMemo } from 'react'
import { projectQuery, useProjectNames, useWorkspaces } from '@/api/hooks'
import type { Project, Workspace } from '@/api/hooks'
import type { AskRequest, Conversation } from './api'

export type Scope =
  | { kind: 'all' }
  | { kind: 'workspace'; workspace: Workspace }
  | { kind: 'project'; workspace: Workspace; project: Project }

/** The workspaces and projects a scope can be: only what the person reads, never more. */
export interface ScopePlaces {
  /** The workspaces the person is a member of; a guest reads none of a workspace's memory. */
  workspaces: Workspace[]
  /** The projects the person reads, in every one of those workspaces. */
  projects: Project[]
  /** Some workspace's projects are still loading. */
  pending: boolean
}

// Outside the hook, so that the combined result keeps its identity while nothing changes.
function combineProjects(results: UseQueryResult<Project[]>[]) {
  return {
    projects: results.flatMap((result) => result.data ?? []),
    pending: results.some((result) => result.isPending),
  }
}

export function useScopePlaces(): ScopePlaces {
  const all = useWorkspaces()
  const workspaces = useMemo(() => all.filter((workspace) => workspace.role !== 'guest'), [all])
  const names = useProjectNames()
  const projects = useQueries({
    queries: workspaces.map((workspace) => ({ ...projectQuery(workspace.id), select: names })),
    combine: combineProjects,
  })
  return useMemo(() => ({ workspaces, ...projects }), [workspaces, projects])
}

/** The places of the screen, read once for its many source rows. */
export const ScopePlacesContext = createContext<ScopePlaces | null>(null)

/** A stable key of a scope, for options and comparisons. */
export function scopeKey(scope: Scope): string {
  if (scope.kind === 'all') return 'all'
  return scope.kind === 'project'
    ? `project:${scope.project.id}`
    : `workspace:${scope.workspace.id}`
}

/**
 * The scope of a workspace or project id, when the person reads it. A project named with a
 * workspace must belong to it.
 */
export function scopeOf(
  places: Pick<ScopePlaces, 'workspaces' | 'projects'>,
  workspaceId: string | null | undefined,
  projectId?: string | null,
): Scope | null {
  if (projectId) {
    const project = places.projects.find((item) => item.id === projectId)
    if (workspaceId && project && project.workspace_id !== workspaceId) return null
    const workspace = places.workspaces.find((item) => item.id === project?.workspace_id)
    return project && workspace ? { kind: 'project', workspace, project } : null
  }
  const workspace = places.workspaces.find((item) => item.id === workspaceId)
  return workspace ? { kind: 'workspace', workspace } : null
}

/** The params that name a scope; `scope=all` keeps its meaning in links made before. */
export const SCOPE_PARAMS = ['scope', 'workspace', 'workspace_id', 'project', 'project_id'] as const

/**
 * The scope in the address. A workspace is named by its slug, or by its ID for a saved
 * conversation; a project by its slug, in the named workspace or the one in the path, or
 * by its ID, or by both when they name the same project. Without any of them, the default: every workspace, unless the sidebar shows
 * one workspace only. Null while what the address names cannot be found among what the
 * person reads (yet), or when its parts are empty or do not belong together: `scope=all`
 * never widens a workspace or project named next to it.
 */
export function scopeFromParams(
  params: URLSearchParams,
  places: Pick<ScopePlaces, 'workspaces' | 'projects'>,
  current: Workspace,
  allByDefault: boolean,
): Scope | null {
  const given = SCOPE_PARAMS.filter((name) => params.has(name))
  if (given.some((name) => !params.get(name))) return null
  if (params.has('scope')) {
    return params.get('scope') === 'all' && given.length === 1 ? { kind: 'all' } : null
  }
  const named = params.get('workspace')
  const byId = params.get('workspace_id')
  const workspace = named
    ? places.workspaces.find((item) => item.slug === named)
    : byId
      ? places.workspaces.find((item) => item.id === byId)
      : current
  if ((named || byId) && (!workspace || (byId && workspace.id !== byId))) return null
  const id = params.get('project_id')
  const byProjectId = id ? scopeOf(places, named || byId ? workspace!.id : null, id) : undefined
  if (byProjectId === null) return null
  const slug = params.get('project')
  if (slug) {
    const project = places.projects.find(
      (item) => item.workspace_id === workspace?.id && item.slug === slug,
    )
    // Named both by slug and by ID, it must be one and the same project.
    if (!workspace || !project || (byProjectId && byProjectId.project.id !== project.id)) {
      return null
    }
    return { kind: 'project', workspace, project }
  }
  if (byProjectId) return byProjectId
  if (named || byId) return { kind: 'workspace', workspace: workspace! }
  return allByDefault ? { kind: 'all' } : { kind: 'workspace', workspace: current }
}

export function scopeParams(params: URLSearchParams, scope: Scope): URLSearchParams {
  const next = new URLSearchParams(params)
  for (const name of SCOPE_PARAMS) next.delete(name)
  if (scope.kind === 'all') next.set('scope', 'all')
  else next.set('workspace', scope.workspace.slug)
  if (scope.kind === 'project') next.set('project', scope.project.slug)
  return next
}

/** The scope a saved conversation keeps; null while its workspace or project is unknown. */
export function scopeOfConversation(
  conversation: Pick<Conversation, 'workspace_id' | 'project_id'>,
  places: Pick<ScopePlaces, 'workspaces' | 'projects'>,
): Scope | null {
  if (!conversation.workspace_id) return { kind: 'all' }
  return scopeOf(places, conversation.workspace_id, conversation.project_id)
}

export function scopeRequest(scope: Scope): Pick<AskRequest, 'workspace_id' | 'project_id'> {
  if (scope.kind === 'all') return {}
  if (scope.kind === 'project') {
    return { workspace_id: scope.workspace.id, project_id: scope.project.id }
  }
  return { workspace_id: scope.workspace.id }
}

/**
 * Whether a question that ends unanswered is logged for knowledge health: never
 * for questions asked of every workspace, and never when the person turned it off.
 */
export function logsUnanswered(
  scope: Pick<Scope, 'kind'>,
  logQuestions: boolean | undefined,
): boolean {
  return scope.kind !== 'all' && logQuestions !== false
}
