import { useTranslation } from 'react-i18next'
import { errorMessage } from '@/api/errors'
import { useToast } from '@/lib/toast'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api, unwrap } from '@/api/client'
import type { Schemas } from '@/api/client'
import { queryKeys } from '@/api/hooks'
import type { Project } from '@/api/hooks'

export type TrashKind = Schemas['TrashEntry']['kind']
export type TrashEntry = Schemas['TrashEntry']
export type TrashSummary = Schemas['TrashSummary']

export const RETENTION_DAYS = 30
const DAY = 86_400_000

export function daysLeft(purgeAt: string, now: number) {
  return Math.max(0, Math.ceil((Date.parse(purgeAt) - now) / DAY))
}

export function useTrashSummary(kind: TrashKind, targetId: string, enabled = true) {
  return useQuery({
    queryKey: ['tenancy-trash', 'summary', kind, targetId],
    queryFn: ({ signal }) =>
      unwrap(
        api.GET('/api/v1/trash/{kind}/{target_id}/summary', {
          params: { path: { kind, target_id: targetId } },
          signal,
        }),
      ),
    enabled,
  })
}

export function useMoveToTrash(
  kind: TrashKind,
  targetId: string,
  onSuccess: (entry: TrashEntry) => void,
  onError: () => void,
) {
  return useMutation({
    mutationFn: (body: Schemas['TrashConfirmation']) =>
      unwrap(
        api.POST('/api/v1/trash/{kind}/{target_id}', {
          params: { path: { kind, target_id: targetId } },
          body,
        }),
      ),
    onSuccess,
    onError,
  })
}

export function useTrash() {
  return useQuery({
    queryKey: ['tenancy-trash', 'personal'],
    queryFn: ({ signal }) => unwrap(api.GET('/api/v1/trash', { signal })),
  })
}

export function useServerTrash() {
  return useQuery({
    queryKey: ['tenancy-trash', 'server'],
    queryFn: ({ signal }) => unwrap(api.GET('/api/v1/instance/workspaces/trash', { signal })),
  })
}

export function useRestore(server: boolean, onRestored: (entry: TrashEntry) => void) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: ({ id, kind }: TrashEntry) =>
      server
        ? unwrap(
            api.POST('/api/v1/instance/workspaces/trash/{workspace_id}/restore', {
              params: { path: { workspace_id: id } },
            }),
          )
        : unwrap(
            api.POST('/api/v1/trash/{kind}/{target_id}/restore', {
              params: { path: { kind, target_id: id } },
            }),
          ),
    onSuccess: (_result, entry) => onRestored(entry),
    onSettled: () => {
      void queryClient.invalidateQueries()
    },
  })
}

/** Puts a project away, or takes it back among the others. */
export function useArchiveProject(workspaceId: string, project: Project) {
  const { t } = useTranslation('settings')
  const client = useQueryClient()
  const notify = useToast()
  return useMutation({
    mutationFn: (archived: boolean) =>
      unwrap(
        api.PATCH('/api/v1/projects/{project_id}', {
          params: { path: { project_id: project.id } },
          body: { archived, confirm_widening: false },
        }),
      ),
    onSuccess: ({ archived }) => {
      void client.invalidateQueries({ queryKey: queryKeys.projects(workspaceId) })
      void client.invalidateQueries({ queryKey: ['project-directory'] })
      notify({
        title: t(archived ? 'archive.done' : 'archive.undone', { name: project.name }),
        description: archived ? t('archive.doneHelp') : undefined,
      })
    },
    onError: (error) =>
      notify({ tone: 'error', title: t('archive.failed'), description: errorMessage(error) }),
  })
}
