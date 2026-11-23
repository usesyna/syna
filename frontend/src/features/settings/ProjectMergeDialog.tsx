import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import type { FormEvent } from 'react'
import { useTranslation } from 'react-i18next'
import { useNavigate } from 'react-router'
import { api, isApiError, unwrap } from '@/api/client'
import { errorMessage } from '@/api/errors'
import { isAdminRole, useProjects } from '@/api/hooks'
import type { Project } from '@/api/hooks'
import { GainedRows } from '@/components/AudienceGain'
import { FormAlert } from '@/components/FormAlert'
import { Button } from '@/components/ui/Button'
import {
  Dialog,
  DialogBody,
  DialogClose,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTrigger,
} from '@/components/ui/Dialog'
import { FormField } from '@/components/ui/FormField'
import { Input, Select } from '@/components/ui/Input'
import { pagePaths } from '@/features/pages/paths'
import { useCurrentWorkspace } from '@/features/shell/WorkspaceContext'

const countKeys = [
  'pages',
  'databases',
  'whiteboards',
  'memory_items',
  'connections',
  'automations',
  'forms',
  'sites',
] as const

const errors = {
  'trash.name_mismatch': 'nameMismatch',
  'project.merge_workspace': 'workspace',
  'project.merge_self': 'self',
  'project.merge_site': 'site',
  'project.merge_ingest': 'ingest',
  'project.merge_questions': 'questions',
  'project.merge_personal_connections': 'personalConnections',
  'project.merge_claude_database': 'claudeDatabase',
  'project.merge_claude_receipts': 'claudeReceipts',
  'project.merge_busy': 'busy',
  'page.tree_forbidden': 'tree',
} as const

export function ProjectMergeAction({ project }: { project: Project }) {
  const { t } = useTranslation('settings')
  const [open, setOpen] = useState(false)
  return (
    <Dialog open={open} onOpenChange={setOpen}>
      <DialogTrigger asChild>
        <Button>{t('merge.action')}</Button>
      </DialogTrigger>
      {open && <ProjectMergeDialog project={project} />}
    </Dialog>
  )
}

function ProjectMergeDialog({ project }: { project: Project }) {
  const { t, i18n } = useTranslation('settings')
  const workspace = useCurrentWorkspace()
  const queryClient = useQueryClient()
  const navigate = useNavigate()
  const [targetId, setTargetId] = useState('')
  const [name, setName] = useState('')
  const projects = useProjects(workspace.id)
  const targets = (projects.data ?? []).filter(
    (item) =>
      item.id !== project.id && item.workspace_id === workspace.id && isAdminRole(item.role),
  )
  const target = targets.find((item) => item.id === targetId)
  const path = { project_id: project.id }
  const preview = useQuery({
    queryKey: ['project-merge-preview', project.id, targetId],
    queryFn: ({ signal }) =>
      unwrap(
        api.GET('/api/v1/projects/{project_id}/merge-into/preview', {
          params: { path, query: { target_project_id: targetId } },
          signal,
        }),
      ),
    enabled: target !== undefined,
    retry: false,
  })
  const merge = useMutation({
    mutationFn: (destination: Project) =>
      unwrap(
        api.POST('/api/v1/projects/{project_id}/merge-into', {
          params: { path },
          body: { target_project_id: destination.id, confirm_name: name },
        }),
      ),
    onSuccess: (result, destination) => {
      void navigate(pagePaths.page(workspace.slug, destination.slug, result.container_page_id), {
        replace: true,
      })
      void queryClient.invalidateQueries({
        predicate: (query) => query.queryKey[0] !== 'project-merge-preview',
      })
    },
  })
  const canMerge =
    target && preview.isSuccess && !preview.isFetching && name === preview.data.source_name
  const pending = merge.isPending
  const error = merge.error ?? preview.error ?? projects.error
  const apiError = isApiError(error) ? error : undefined
  const code = apiError?.code ? errors[apiError.code as keyof typeof errors] : undefined
  const { count, kind, level_rank: level } = apiError?.params ?? {}
  const translation =
    code === 'claudeDatabase' && (kind === 'diary' || kind === 'tasks')
      ? (`claudeDatabase_${kind}` as const)
      : code
  const number = new Intl.NumberFormat(i18n.language)

  function submit(event: FormEvent) {
    event.preventDefault()
    if (canMerge && !pending) merge.mutate(target)
  }

  return (
    <DialogContent
      onEscapeKeyDown={(event) => pending && event.preventDefault()}
      onInteractOutside={(event) => pending && event.preventDefault()}
    >
      <form onSubmit={submit} className="flex max-h-[calc(100dvh-2rem)] flex-col">
        <DialogHeader title={t('merge.action')} closable={!pending} />
        <DialogBody className="min-h-0 space-y-4 overflow-y-auto">
          <DialogDescription>
            {t('merge.description', { name: preview.data?.source_name ?? project.name })}
          </DialogDescription>
          {projects.isPending ? <p role="status">{t('merge.loadingProjects')}</p> : null}
          {projects.isSuccess && targets.length === 0 ? <p>{t('merge.noTargets')}</p> : null}
          {targets.length > 0 ? (
            <FormField label={t('merge.target')}>
              <Select
                value={targetId}
                disabled={pending}
                onChange={(event) => {
                  setTargetId(event.target.value)
                  setName('')
                  merge.reset()
                }}
              >
                <option value="" disabled>
                  {t('merge.choose')}
                </option>
                {targets.map((item) => (
                  <option key={item.id} value={item.id}>
                    {item.name}
                  </option>
                ))}
              </Select>
            </FormField>
          ) : null}
          {target && preview.isFetching ? <p role="status">{t('merge.loadingPreview')}</p> : null}
          {error ? (
            <FormAlert>
              {translation
                ? t(`merge.errors.${translation}`, {
                    count: typeof count === 'number' ? count : undefined,
                    level: typeof level === 'number' ? number.format(level) : undefined,
                  })
                : errorMessage(error)}
            </FormAlert>
          ) : null}
          {target && preview.data && !preview.isError ? (
            <>
              <div className="space-y-2">
                <h3 className="text-sm font-semibold text-fg">{t('merge.countsTitle')}</h3>
                <ul className="grid grid-cols-2 gap-x-4 gap-y-1 text-sm">
                  {countKeys.map((key) => (
                    <li key={key}>
                      <span className="font-semibold text-fg tabular-nums">
                        {number.format(preview.data.counts[key])}
                      </span>{' '}
                      {t(`merge.counts.${key}`, { count: preview.data.counts[key] })}
                    </li>
                  ))}
                </ul>
                {preview.data.counts.sites > 0 ? (
                  <p className="text-sm">{t('merge.siteReview')}</p>
                ) : null}
              </div>
              <div aria-live="polite" className="space-y-2 text-sm">
                <p className="font-semibold text-fg">
                  {t('merge.gain', { count: preview.data.gained_total })}
                </p>
                <GainedRows workspaceId={workspace.id} gained={preview.data.gained_access} />
              </div>
              <FormField label={t('merge.confirmName', { name: preview.data.source_name })}>
                <Input
                  value={name}
                  disabled={pending}
                  onChange={(event) => setName(event.target.value)}
                  autoComplete="off"
                  spellCheck={false}
                />
              </FormField>
            </>
          ) : null}
        </DialogBody>
        <DialogFooter>
          <DialogClose asChild>
            <Button disabled={pending}>{t('project.cancel')}</Button>
          </DialogClose>
          <Button type="submit" variant="destructive" disabled={!canMerge} loading={pending}>
            {t('merge.submit')}
          </Button>
        </DialogFooter>
      </form>
    </DialogContent>
  )
}
