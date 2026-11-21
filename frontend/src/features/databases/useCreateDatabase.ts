import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { useNavigate } from 'react-router'
import { api, unwrap } from '@/api/client'
import { errorMessage } from '@/api/errors'
import type { Project, Workspace } from '@/api/hooks'
import { invalidatePages } from '@/features/pages/api'
import { pagePaths } from '@/features/pages/paths'
import { useToast } from '@/lib/toast'
import { databaseKeys, invalidateSubpageValues } from './api'

/** Creates a database in a project, at the top or inside a page, and opens it. */
export function useCreateDatabase(workspace: Workspace | undefined) {
  const { t } = useTranslation('databases')
  const navigate = useNavigate()
  const queryClient = useQueryClient()
  const notify = useToast()
  const create = useMutation({
    mutationFn: ({ project, parentId }: { project: Project; parentId: string | null }) =>
      unwrap(
        api.POST('/api/v1/projects/{project_id}/databases', {
          params: { path: { project_id: project.id } },
          body: { title: '', parent_id: parentId },
        }),
      ),
  })
  return {
    creating: create.isPending,
    createDatabase: (project: Project, parentId: string | null = null) => {
      if (!workspace) return
      create.mutate(
        { project, parentId },
        {
          onSuccess: (database) => {
            queryClient.setQueryData(databaseKeys.detail(database.id), database)
            void invalidatePages(queryClient)
            if (database.parent_id) void invalidateSubpageValues(queryClient)
            void queryClient.invalidateQueries({ queryKey: databaseKeys.list(workspace.id) })
            void navigate(pagePaths.page(workspace.slug, project.slug, database.id), {
              state: { created: true },
            })
          },
          onError: (error) =>
            notify({
              tone: 'error',
              title: t('database.createFailed'),
              description: errorMessage(error),
            }),
        },
      )
    },
  }
}
