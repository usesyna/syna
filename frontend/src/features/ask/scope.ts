/** Where a question is asked: one project, the current workspace, or every workspace. */
import type { Project, Workspace } from '@/api/hooks'
import type { AskRequest, Conversation } from './api'

export type Scope =
  | { kind: 'project'; project: Pick<Project, 'id' | 'name' | 'slug'> }
  | { kind: 'workspace' }
  | { kind: 'all' }

/** The scope chosen in the address: ?project=<slug>, ?scope=all, or the workspace. */
export function scopeFromParams(params: URLSearchParams, projects: Project[] | undefined): Scope {
  if (params.get('scope') === 'all') return { kind: 'all' }
  const slug = params.get('project')
  const project = slug ? projects?.find((item) => item.slug === slug) : undefined
  return project ? { kind: 'project', project } : { kind: 'workspace' }
}

export function scopeParams(params: URLSearchParams, scope: Scope): URLSearchParams {
  const next = new URLSearchParams(params)
  next.delete('scope')
  next.delete('project')
  if (scope.kind === 'all') next.set('scope', 'all')
  if (scope.kind === 'project') next.set('project', scope.project.slug)
  return next
}

/** The scope a saved conversation keeps. */
export function scopeOfConversation(
  conversation: Pick<Conversation, 'workspace_id' | 'project_id'>,
  projects: Project[] | undefined,
): Scope {
  if (!conversation.workspace_id) return { kind: 'all' }
  const project = projects?.find((item) => item.id === conversation.project_id)
  if (conversation.project_id && project) return { kind: 'project', project }
  return { kind: 'workspace' }
}

export function scopeRequest(
  scope: Scope,
  workspace: Workspace,
): Pick<AskRequest, 'workspace_id' | 'project_id'> {
  if (scope.kind === 'all') return {}
  if (scope.kind === 'project') return { workspace_id: workspace.id, project_id: scope.project.id }
  return { workspace_id: workspace.id }
}

/** A project link may be rendered before its slug can be resolved. */
export function starterTopicScope(params: URLSearchParams, scope: Scope, workspace: Workspace) {
  if (params.get('project') && scope.kind === 'workspace') return undefined
  return scopeRequest(scope, workspace)
}

/**
 * Whether a question that ends unanswered is logged for knowledge health: never
 * for questions asked of every workspace, and never when the person turned it off.
 */
export function logsUnanswered(scope: Scope, logQuestions: boolean | undefined): boolean {
  return scope.kind !== 'all' && logQuestions !== false
}
