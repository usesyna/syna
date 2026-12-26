import { isAdminRole, mayDo } from '@/api/hooks'
import type { Project, Role, Workspace } from '@/api/hooks'
import type { Connection, ConnectionScope } from './api'

interface Viewer {
  role: Role
  kind: 'company' | 'personal' | string
  userId: string | undefined
}

/**
 * Shared connections are managed by workspace admins; a personal one by its
 * owner, while they can still edit; an instance one by the instance admins who see it. Others may see a shared connection (the
 * editors of its project) but not change it.
 */
export function canManage(connection: Connection, viewer: Viewer): boolean {
  // Only instance admins, in a browser session, ever receive an instance connection.
  if (connection.scope === 'instance') return true
  if (connection.scope === 'personal') {
    return connection.owner_id === viewer.userId && viewer.role !== 'viewer'
  }
  return isAdminRole(viewer.role)
}

/** The kinds of connection this person may create here, the first being the default. */
export function creatableScopes(
  viewer: Pick<Workspace, 'role' | 'kind' | 'role_needed'>,
): ConnectionScope[] {
  const personal: ConnectionScope[] = mayDo(viewer, 'personal_sources') ? ['personal'] : []
  return viewer.kind !== 'personal' && isAdminRole(viewer.role) ? ['shared', ...personal] : personal
}

/** Projects a connection may import into: those the person edits. */
export function targetProjects<T extends Pick<Project, 'role'>>(projects: T[]): T[] {
  return projects.filter((project) => ['owner', 'admin', 'editor'].includes(project.role))
}
