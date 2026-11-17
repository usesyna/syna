import { useMutation, useQueryClient } from '@tanstack/react-query'
import { TriangleAlert } from 'lucide-react'
import { useState } from 'react'
import type { FormEvent } from 'react'
import { useTranslation } from 'react-i18next'
import { api, unwrap } from '@/api/client'
import type { Schemas } from '@/api/client'
import { errorMessage } from '@/api/errors'
import { useLevels, useProjects, useWorkspaces } from '@/api/hooks'
import { ChoiceList } from '@/components/ChoiceList'
import { CopyField } from '@/components/CopyField'
import { FormAlert } from '@/components/FormAlert'
import { levelName } from '@/components/LevelTag'
import { Button } from '@/components/ui/Button'
import { Checkbox } from '@/components/ui/Checkbox'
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
import { useWorkspaceLabel } from '@/features/shell/workspaceLabel'
import { isCancelled, useConfirmed } from './confirmation'
import { EXPIRY_CHOICES, expiryFrom, tokenKeys } from './tokens'
import type { ExpiryChoice } from './tokens'

type Access = 'read' | 'write'
const ALL = 'all'

interface CreateTokenDialogProps {
  open: boolean
  onOpenChange: (open: boolean) => void
}

export function CreateTokenDialog({ open, onOpenChange }: CreateTokenDialogProps) {
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="flex max-h-[calc(100dvh-2rem)] w-130 flex-col">
        {open ? <CreateTokenForm /> : null}
      </DialogContent>
    </Dialog>
  )
}

function CreateTokenForm() {
  const { t } = useTranslation('account')
  const { t: tCommon } = useTranslation()
  const queryClient = useQueryClient()
  const workspaces = useWorkspaces()
  const label = useWorkspaceLabel()
  const [name, setName] = useState('')
  const [workspaceId, setWorkspaceId] = useState<string>(ALL)
  const [access, setAccess] = useState<Access>('read')
  const [projectIds, setProjectIds] = useState<string[]>([])
  const [maxLevel, setMaxLevel] = useState<string>(ALL)
  const [expiry, setExpiry] = useState<ExpiryChoice>('90')
  const [conversations, setConversations] = useState(false)
  const confirmed = useConfirmed()
  const [showErrors, setShowErrors] = useState(false)

  const workspace = workspaces.find((item) => item.id === workspaceId)
  const projects = useProjects(workspace?.id)
  const levels = useLevels(workspace?.kind === 'company' ? workspace.id : undefined)

  const create = useMutation({
    // With two-step verification on, the API may ask for a fresh code first: the same request
    // is sent again once the person has confirmed.
    mutationFn: (body: Schemas['TokenCreate']) =>
      confirmed(() => unwrap(api.POST('/api/v1/auth/tokens', { body }))),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: tokenKeys.all }),
  })

  if (create.isSuccess) {
    return (
      <>
        <DialogHeader title={t('create.createdTitle')} closable={false} />
        <DialogBody className="space-y-4">
          <DialogDescription className="flex items-start gap-2 rounded-md bg-warning-soft px-3 py-2.5 text-sm text-warning-text">
            <TriangleAlert aria-hidden className="mt-px" />
            {t('create.createdLead')}
          </DialogDescription>
          <CopyField value={create.data.token} label={t('create.tokenLabel')} />
          <p className="text-sm text-fg-subtle">{t('create.usage')}</p>
        </DialogBody>
        <DialogFooter>
          <DialogClose asChild>
            <Button variant="primary">{t('create.done')}</Button>
          </DialogClose>
        </DialogFooter>
      </>
    )
  }

  const nameError = showErrors && !name.trim() ? t('create.nameRequired') : undefined

  function chooseWorkspace(id: string) {
    setWorkspaceId(id)
    setProjectIds([])
    setMaxLevel(ALL)
  }

  function submit(event: FormEvent) {
    event.preventDefault()
    setShowErrors(true)
    if (!name.trim()) return
    create.mutate({
      name: name.trim(),
      workspace_id: workspace?.id ?? null,
      read_only: access === 'read',
      include_conversations: conversations,
      project_ids: workspace && projectIds.length > 0 ? projectIds : null,
      max_level_rank: workspace && maxLevel !== ALL ? Number(maxLevel) : null,
      expires_at: expiryFrom(expiry),
    })
  }

  const allowedLevels = (levels.data ?? []).filter(
    (level) => workspace && level.rank <= workspace.clearance_rank,
  )

  return (
    <form onSubmit={submit} noValidate className="flex min-h-0 flex-col">
      <DialogHeader title={t('create.title')} />
      <DialogBody className="min-h-0 space-y-5 overflow-y-auto">
        <DialogDescription className="sr-only">{t('tokens.lead')}</DialogDescription>
        {create.isError && !isCancelled(create.error) ? (
          <FormAlert>{errorMessage(create.error)}</FormAlert>
        ) : null}
        <FormField label={t('create.name')} help={t('create.nameHelp')} error={nameError}>
          <Input
            autoFocus
            placeholder={t('create.namePlaceholder')}
            value={name}
            onChange={(event) => setName(event.target.value)}
            maxLength={120}
          />
        </FormField>

        <FormField label={t('create.workspace')} help={t('create.workspaceHelp')}>
          <Select value={workspaceId} onChange={(event) => chooseWorkspace(event.target.value)}>
            <option value={ALL}>{t('create.allWorkspaces')}</option>
            {workspaces.map((item) => (
              <option key={item.id} value={item.id}>
                {label(item)}
              </option>
            ))}
          </Select>
        </FormField>

        <ChoiceList<Access>
          legend={t('create.access')}
          value={access}
          onValueChange={setAccess}
          choices={[
            { value: 'read', label: t('create.readOnly'), description: t('create.readOnlyHelp') },
            {
              value: 'write',
              label: t('create.readWrite'),
              description: t('create.readWriteHelp'),
            },
          ]}
        />

        {workspace ? (
          <fieldset className="grid gap-1.5">
            <legend className="mb-1.5 flex items-baseline gap-2 text-sm font-semibold">
              {t('create.projects')}
              <span className="font-regular text-fg-subtle">{tCommon('ui.optional')}</span>
            </legend>
            <p className="-mt-1 mb-1 text-xs leading-snug text-fg-subtle">
              {t('create.projectsHelp')}
            </p>
            {projects.isPending ? (
              <Skeleton className="w-1/2" />
            ) : (
              <div className="grid gap-2">
                {(projects.data ?? []).map((project) => (
                  <Checkbox
                    key={project.id}
                    label={project.name}
                    checked={projectIds.includes(project.id)}
                    onCheckedChange={(checked) =>
                      setProjectIds((current) =>
                        checked === true
                          ? [...current, project.id]
                          : current.filter((id) => id !== project.id),
                      )
                    }
                  />
                ))}
              </div>
            )}
          </fieldset>
        ) : null}

        {workspace?.kind === 'company' ? (
          <FormField label={t('create.level')} help={t('create.levelHelp')} optional>
            {levels.isPending ? (
              <Skeleton className="h-(--control-md)" />
            ) : (
              <Select value={maxLevel} onChange={(event) => setMaxLevel(event.target.value)}>
                <option value={ALL}>{t('create.levelAll')}</option>
                {allowedLevels.map((level) => (
                  <option key={level.id} value={String(level.rank)}>
                    {levelName(level, tCommon)}
                  </option>
                ))}
              </Select>
            )}
          </FormField>
        ) : null}

        <fieldset className="grid gap-1.5">
          <legend className="mb-1.5 text-sm font-semibold">{t('create.conversations')}</legend>
          <Checkbox
            label={t('create.conversationsLabel')}
            checked={conversations}
            onCheckedChange={(checked) => setConversations(checked === true)}
          />
          <p className="text-xs leading-snug text-fg-subtle">{t('create.conversationsHelp')}</p>
        </fieldset>

        <FormField label={t('create.expiry')} help={t('create.expiryHelp')}>
          <Select
            value={expiry}
            onChange={(event) => setExpiry(event.target.value as ExpiryChoice)}
          >
            {EXPIRY_CHOICES.map((choice) => (
              <option key={choice} value={choice}>
                {choice === 'never'
                  ? t('create.noExpiry')
                  : choice === '365'
                    ? t('create.year')
                    : t('create.days', { count: Number(choice) })}
              </option>
            ))}
          </Select>
        </FormField>
      </DialogBody>
      <DialogFooter>
        <DialogClose asChild>
          <Button>{t('create.cancel')}</Button>
        </DialogClose>
        <Button type="submit" variant="primary" loading={create.isPending}>
          {t('create.submit')}
        </Button>
      </DialogFooter>
    </form>
  )
}
