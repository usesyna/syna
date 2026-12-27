import { isAdminRole, useProjects } from '@/api/hooks'
import { canEdit } from '@/features/pages/roles'
import { useCurrentWorkspace } from '@/features/shell/WorkspaceContext'

/** Where the agents of this person may work: for who is not an admin, only where they write. */
export function useAgentProjects() {
  const workspace = useCurrentWorkspace()
  const projects = useProjects(workspace.id).data ?? []
  return isAdminRole(workspace.role)
    ? projects
    : projects.filter((project) => canEdit(project.role))
}
