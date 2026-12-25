import { useQueryClient } from '@tanstack/react-query'
import { api, unwrap } from '@/api/client'
import type { Schemas } from '@/api/client'
import { queryKeys } from '@/api/hooks'
import type { Me } from '@/api/hooks'
import { databaseKeys } from '@/features/databases/api'
import { pageKeys } from '@/features/pages/api'
import { useCurrentWorkspace } from '@/features/shell/WorkspaceContext'

/** Saves something of the workspace itself (its name, its icon, how its pages open). */
export function useSaveWorkspace(): (body: Schemas['WorkspaceUpdate']) => Promise<void> {
  const workspace = useCurrentWorkspace()
  const queryClient = useQueryClient()
  return async (body) => {
    const updated = await unwrap(
      api.PATCH('/api/v1/workspaces/{workspace_id}', {
        params: { path: { workspace_id: workspace.id } },
        body,
      }),
    )
    const { name, icon, page_display } = updated
    queryClient.setQueryData<Me | null>(
      queryKeys.me,
      (me) =>
        me && {
          ...me,
          workspaces: me.workspaces.map((item) =>
            item.id === workspace.id ? { ...item, name, icon, page_display } : item,
          ),
        },
    )
    // The pages carry how they open.
    if (body.page_display) {
      void queryClient.invalidateQueries({ queryKey: pageKeys.all })
      void queryClient.invalidateQueries({ queryKey: databaseKeys.all })
    }
  }
}
