import { Navigate, useParams } from 'react-router'
import { useCurrentWorkspace } from '@/features/shell/WorkspaceContext'
import { paths } from '@/lib/paths'

/** `settings/projects`: the list of projects is "All projects" now. */
export function ToAllProjects() {
  const workspace = useCurrentWorkspace()
  return <Navigate to={paths.projects(workspace.slug)} replace />
}

/** `settings/projects/:project`: a project's settings are a tab of its page now. */
export function ToProjectSettings() {
  const workspace = useCurrentWorkspace()
  const { project } = useParams()
  return <Navigate to={paths.projectSettings(workspace.slug, project ?? '')} replace />
}
