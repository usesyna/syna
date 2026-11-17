import { personalWorkspace } from '@/api/hooks'
import type { Workspace } from '@/api/hooks'
import { lastWorkspace } from '@/lib/paths'

/**
 * Where a person lands without a workspace in the address: the one used last;
 * otherwise their first company, where the shared work is; their personal space
 * only when it is all they have.
 */
export function landingWorkspace(workspaces: Workspace[]): Workspace | undefined {
  return (
    workspaces.find((workspace) => workspace.slug === lastWorkspace()) ??
    workspaces.find((workspace) => workspace.kind !== 'personal') ??
    personalWorkspace(workspaces) ??
    workspaces[0]
  )
}
