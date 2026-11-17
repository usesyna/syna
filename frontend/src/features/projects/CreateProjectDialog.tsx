import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import type { FormEvent } from 'react'
import { useTranslation } from 'react-i18next'
import { useNavigate } from 'react-router'
import { api, unwrap } from '@/api/client'
import type { Schemas } from '@/api/client'
import { errorMessage } from '@/api/errors'
import { queryKeys, useDefaultProject, useLevels } from '@/api/hooks'
import type { Workspace } from '@/api/hooks'
import { ChoiceList } from '@/components/ChoiceList'
import { FormAlert } from '@/components/FormAlert'
import { levelName } from '@/components/LevelTag'
import { Button } from '@/components/ui/Button'
import {
  Dialog,
  DialogBody,
  DialogClose,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
} from '@/components/ui/Dialog'
import { FormField } from '@/components/ui/FormField'
import { Input, Select } from '@/components/ui/Input'
import { Skeleton } from '@/components/ui/Skeleton'
import { paths } from '@/lib/paths'
import { useToast } from '@/lib/toast'

type Visibility = Schemas['ProjectVisibility']
type ReviewMode = Schemas['FactReviewMode']

interface CreateProjectDialogProps {
  workspace: Workspace
  /** How the workspace is named in the interface. */
  workspaceLabel: string
  open: boolean
  onOpenChange: (open: boolean) => void
}

export function CreateProjectDialog({
  workspace,
  workspaceLabel,
  open,
  onOpenChange,
}: CreateProjectDialogProps) {
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="flex max-h-[calc(100dvh-2rem)] w-130 flex-col">
        {open ? (
          <CreateProjectForm
            workspace={workspace}
            workspaceLabel={workspaceLabel}
            onDone={() => onOpenChange(false)}
          />
        ) : null}
      </DialogContent>
    </Dialog>
  )
}

function CreateProjectForm({
  workspace,
  workspaceLabel,
  onDone,
}: {
  workspace: Workspace
  workspaceLabel: string
  onDone: () => void
}) {
  const { t } = useTranslation('projects')
  const { t: tCommon } = useTranslation()
  const queryClient = useQueryClient()
  const navigate = useNavigate()
  const notify = useToast()
  const isPersonal = workspace.kind === 'personal'
  const levels = useLevels(workspace.id)
  const general = useDefaultProject(workspace.id)

  const [name, setName] = useState('')
  const [visibility, setVisibility] = useState<Visibility>('workspace')
  const [level, setLevel] = useState<number | null>(null)
  const [reviewMode, setReviewMode] = useState<ReviewMode>('auto')
  const [showErrors, setShowErrors] = useState(false)

  // Levels the creator may assign: up to their own clearance.
  const allowed = (levels.data ?? []).filter((item) => item.rank <= workspace.clearance_rank)
  // Start from the level of the General project, the workspace's own default.
  const fallback =
    allowed.find((item) => item.rank === general?.default_level_rank) ?? allowed[0] ?? null
  const chosenLevel = level ?? fallback?.rank ?? null

  const create = useMutation({
    mutationFn: (body: Schemas['ProjectCreate']) =>
      unwrap(
        api.POST('/api/v1/workspaces/{workspace_id}/projects', {
          params: { path: { workspace_id: workspace.id } },
          body,
        }),
      ),
    onSuccess: async (project) => {
      await queryClient.invalidateQueries({ queryKey: queryKeys.projects(workspace.id) })
      notify({ title: t('create.created', { name: project.name }) })
      onDone()
      void navigate(paths.project(workspace.slug, project.slug))
    },
  })

  const nameError = showErrors && !name.trim() ? t('create.nameRequired') : undefined

  function submit(event: FormEvent) {
    event.preventDefault()
    setShowErrors(true)
    if (!name.trim() || chosenLevel === null) return
    create.mutate({
      name: name.trim(),
      visibility: isPersonal ? 'workspace' : visibility,
      default_level_rank: chosenLevel,
      fact_review_mode: reviewMode,
    })
  }

  return (
    <form onSubmit={submit} noValidate className="flex min-h-0 flex-col">
      <DialogHeader title={t('create.title')} />
      <DialogBody className="min-h-0 space-y-5 overflow-y-auto">
        <DialogDescription>{t('create.lead')}</DialogDescription>
        {create.isError ? <FormAlert>{errorMessage(create.error)}</FormAlert> : null}
        <FormField label={t('create.name')} error={nameError}>
          <Input
            autoFocus
            placeholder={t('create.namePlaceholder')}
            value={name}
            onChange={(event) => setName(event.target.value)}
            maxLength={120}
          />
        </FormField>

        {isPersonal ? null : (
          <>
            <ChoiceList<Visibility>
              legend={t('create.visibility')}
              value={visibility}
              onValueChange={setVisibility}
              choices={[
                {
                  value: 'workspace',
                  label: t('create.workspace', { workspace: workspaceLabel }),
                  description: t('create.workspaceHelp'),
                },
                {
                  value: 'private',
                  label: t('create.private'),
                  description: t('create.privateHelp'),
                },
              ]}
            />
            <FormField label={t('create.level')} help={t('create.levelHelp')}>
              {levels.isPending ? (
                <Skeleton className="h-(--control-md)" />
              ) : (
                <Select
                  value={chosenLevel ?? ''}
                  onChange={(event) => setLevel(Number(event.target.value))}
                >
                  {allowed.map((item) => (
                    <option key={item.id} value={item.rank}>
                      {levelName(item, tCommon)}
                    </option>
                  ))}
                </Select>
              )}
            </FormField>
          </>
        )}

        <ChoiceList<ReviewMode>
          legend={t('create.review')}
          help={t('create.reviewHelp')}
          value={reviewMode}
          onValueChange={setReviewMode}
          choices={[
            { value: 'auto', label: t('create.auto'), description: t('create.autoHelp') },
            { value: 'queue', label: t('create.queue'), description: t('create.queueHelp') },
          ]}
        />
      </DialogBody>
      <DialogFooter>
        <DialogClose asChild>
          <Button>{t('create.cancel')}</Button>
        </DialogClose>
        <Button
          type="submit"
          variant="primary"
          loading={create.isPending}
          disabled={chosenLevel === null}
        >
          {t('create.submit')}
        </Button>
      </DialogFooter>
    </form>
  )
}
