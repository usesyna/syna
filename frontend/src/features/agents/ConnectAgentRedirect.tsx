import { Navigate, useSearchParams } from 'react-router'
import { useWorkspaces } from '@/api/hooks'
import { useCurrentWorkspace } from '@/features/shell/WorkspaceContext'
import { paths } from '@/lib/paths'

/** `/connect-agent`: the settings of the workspace it names, or of the one in use. */
export function ConnectAgentRedirect() {
  const [params] = useSearchParams()
  const current = useCurrentWorkspace()
  const named = useWorkspaces().find((item) => item.slug === params.get('workspace'))
  return <Navigate to={paths.connectAgent((named ?? current).slug)} replace />
}
