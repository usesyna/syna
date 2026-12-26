import { useLocation } from 'react-router'
import { useViewer } from '../lines/context'
import { AgentPage } from './workspaceAgents/AgentPage'
import { AgentsList } from './workspaceAgents/AgentsList'

/** The agents of a workspace, or one of them when the address names it. */
export default function WorkspaceAgentsPage() {
  const { workspace } = useViewer()
  const { pathname } = useLocation()
  // Drawn by the search too, over the address of any other page.
  const agent = /^\/settings\/w\/([^/]+)\/agents\/([^/]+)\/?$/.exec(pathname)
  if (agent && 'slug' in workspace && decodeURIComponent(agent[1]!) === workspace.slug)
    return <AgentPage key={agent[2]} agentId={agent[2]!} />
  return <AgentsList />
}
