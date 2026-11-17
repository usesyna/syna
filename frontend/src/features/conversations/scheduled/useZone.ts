import { useWorkspaces } from '@/api/hooks'
import { browserZone } from './time'

/**
 * The time zone of the workspace, which is what "9:00" means in it; the browser's until it is
 * known. It comes with the workspace every member has, not from the settings only admins read.
 */
export function useWorkspaceZone(workspaceId: string): { zone: string; fromWorkspace: boolean } {
  const zone = useWorkspaces().find((workspace) => workspace.id === workspaceId)?.time_zone
  return { zone: zone || browserZone(), fromWorkspace: Boolean(zone) }
}
