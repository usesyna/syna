import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import type { FormEvent } from 'react'
import { useTranslation } from 'react-i18next'
import { useNavigate } from 'react-router'
import { api, unwrap } from '@/api/client'
import { errorMessage } from '@/api/errors'
import { queryKeys } from '@/api/hooks'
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
} from '@/components/ui/Dialog'
import { FormField } from '@/components/ui/FormField'
import { Input } from '@/components/ui/Input'
import { browserZone } from '@/features/conversations/scheduled/time'
import { paths } from '@/lib/paths'
import { useToast } from '@/lib/toast'

interface CreateWorkspaceDialogProps {
  open: boolean
  onOpenChange: (open: boolean) => void
}

export function CreateWorkspaceDialog({ open, onOpenChange }: CreateWorkspaceDialogProps) {
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent>
        {/* Mounted only while open, so every opening starts from an empty form. */}
        {open ? <CreateWorkspaceForm onDone={() => onOpenChange(false)} /> : null}
      </DialogContent>
    </Dialog>
  )
}

function CreateWorkspaceForm({ onDone }: { onDone: () => void }) {
  const { t } = useTranslation('shell')
  const queryClient = useQueryClient()
  const navigate = useNavigate()
  const notify = useToast()
  const [name, setName] = useState('')
  const [showErrors, setShowErrors] = useState(false)

  const create = useMutation({
    mutationFn: (workspaceName: string) =>
      unwrap(
        api.POST('/api/v1/workspaces', {
          body: { name: workspaceName, time_zone: browserZone() },
        }),
      ),
    onSuccess: async (workspace) => {
      await queryClient.invalidateQueries({ queryKey: queryKeys.me })
      notify({ title: t('newWorkspace.created', { name: workspace.name }) })
      onDone()
      void navigate(paths.workspace(workspace.slug))
    },
  })

  const nameError = showErrors && !name.trim() ? t('newWorkspace.nameRequired') : undefined

  function submit(event: FormEvent) {
    event.preventDefault()
    setShowErrors(true)
    if (!name.trim()) return
    create.mutate(name.trim())
  }

  return (
    <form onSubmit={submit} noValidate>
      <DialogHeader title={t('newWorkspace.title')} />
      <DialogBody className="space-y-4">
        <DialogDescription>{t('newWorkspace.lead')}</DialogDescription>
        {create.isError ? <FormAlert>{errorMessage(create.error)}</FormAlert> : null}
        <FormField
          label={t('newWorkspace.name')}
          help={t('newWorkspace.nameHelp')}
          error={nameError}
        >
          <Input
            autoFocus
            autoComplete="organization"
            placeholder={t('newWorkspace.namePlaceholder')}
            value={name}
            onChange={(event) => setName(event.target.value)}
            maxLength={120}
          />
        </FormField>
      </DialogBody>
      <DialogFooter>
        <DialogClose asChild>
          <Button>{t('newWorkspace.cancel')}</Button>
        </DialogClose>
        <Button type="submit" variant="primary" loading={create.isPending}>
          {t('newWorkspace.create')}
        </Button>
      </DialogFooter>
    </form>
  )
}
