import { useQueryClient } from '@tanstack/react-query'
import { api, unwrap } from '@/api/client'
import type { Schemas } from '@/api/client'
import { queryKeys } from '@/api/hooks'
import type { Project } from '@/api/hooks'
import { databaseKeys } from '@/features/databases/api'
import { pageKeys } from '@/features/pages/api'
import { settingsKeys } from '../../api'

/** Saves something of a project and refreshes what shows it. */
export function useSaveProject(project: Project) {
  const queryClient = useQueryClient()
  return async (body: Schemas['ProjectUpdate']) => {
    await unwrap(
      api.PATCH('/api/v1/projects/{project_id}', {
        params: { path: { project_id: project.id } },
        body,
      }),
    )
    // The pages show their width, their fields and when they are checked next.
    if (
      body.page_display ||
      body.verification_days != null ||
      body.verification_reset_on_edit != null
    ) {
      void queryClient.invalidateQueries({ queryKey: pageKeys.all })
      void queryClient.invalidateQueries({ queryKey: databaseKeys.all })
    }
    void queryClient.invalidateQueries({ queryKey: ['project-directory'] })
    await Promise.all([
      queryClient.invalidateQueries({ queryKey: queryKeys.projects(project.workspace_id) }),
      body.visibility &&
        queryClient.invalidateQueries({ queryKey: settingsKeys.access(project.workspace_id) }),
    ])
  }
}
