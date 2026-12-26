import { useQueryClient } from '@tanstack/react-query'
import { api, unwrap } from '@/api/client'
import type { Schemas } from '@/api/client'
import { queryKeys } from '@/api/hooks'
import { retentionKeys } from '@/features/retention/api'
import { settingsKeys } from '@/features/settings/api'
import { useCurrentWorkspace } from '@/features/shell/WorkspaceContext'

export type ChatSettings = Omit<Schemas['WorkspaceSettings'], 'models'>
export type ChatChange = Schemas['WorkspaceSettingsInput']

/** Saves settings of the workspace and keeps the new ones on screen. */
export function useChangeSettings(): (body: ChatChange) => Promise<void> {
  const workspace = useCurrentWorkspace()
  const queryClient = useQueryClient()
  return async (body) => {
    const updated = await unwrap(
      api.PATCH('/api/v1/workspaces/{workspace_id}/settings', {
        params: { path: { workspace_id: workspace.id } },
        body,
      }),
    )
    queryClient.setQueryData(settingsKeys.settings(workspace.id), updated)
    void queryClient.invalidateQueries({ queryKey: settingsKeys.rules(workspace.id) })
    // Whether messages expire depends on the hold too.
    if ('legal_hold' in body) await queryClient.invalidateQueries({ queryKey: retentionKeys.all })
    // The conversations learn how a call starts from the workspace.
    if ('calls' in body || 'call_link_template' in body)
      await queryClient.invalidateQueries({ queryKey: queryKeys.me })
  }
}
