import { useWorkspaceSettings } from '@/features/settings/api'
import { browserZone } from './time'

/** The time zone of the workspace, which is what "9:00" means in it; the browser's until it is known. */
export function useWorkspaceZone(workspaceId: string): { zone: string; fromWorkspace: boolean } {
  const settings = useWorkspaceSettings(workspaceId)
  const zone = settings.data?.time_zone
  return { zone: zone || browserZone(), fromWorkspace: Boolean(zone) }
}
