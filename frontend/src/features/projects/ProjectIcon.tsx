import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { api, unwrap } from '@/api/client'
import { errorMessage } from '@/api/errors'
import { isAdminRole, queryKeys } from '@/api/hooks'
import type { Project } from '@/api/hooks'
import { Avatar } from '@/components/ui/Avatar'
import { IconPicker } from '@/features/pages/IconPicker'
import { useToast } from '@/lib/toast'

/** The icon in a project's header; whoever manages the project clicks it to choose another. */
export function ProjectIcon({ project }: { project: Project }) {
  const { t } = useTranslation('pages')
  const queryClient = useQueryClient()
  const notify = useToast()
  const change = useMutation({
    mutationFn: (icon: string | null) =>
      unwrap(
        api.PATCH('/api/v1/projects/{project_id}', {
          params: { path: { project_id: project.id } },
          body: { icon },
        }),
      ),
    onSuccess: () =>
      queryClient.invalidateQueries({ queryKey: queryKeys.projects(project.workspace_id) }),
    onError: (error) => notify({ title: errorMessage(error) }),
  })
  const mark = (
    <Avatar name={project.name} icon={project.icon} shape="square" size="lg" decorative />
  )
  if (!isAdminRole(project.role)) return mark
  return (
    <IconPicker value={project.icon ?? null} onChange={(icon) => change.mutate(icon)}>
      <button
        type="button"
        aria-label={t('icon.change')}
        className="cursor-pointer rounded-xs transition-opacity duration-(--duration-fast) ease-out hover:opacity-80 focus-visible:shadow-focus focus-visible:outline-none"
      >
        {mark}
      </button>
    </IconPicker>
  )
}
