import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import type { FormEvent } from 'react'
import { useTranslation } from 'react-i18next'
import { api, unwrap } from '@/api/client'
import type { Schemas } from '@/api/client'
import { errorMessage } from '@/api/errors'
import { useDefaultProject, useInstance, useLevels } from '@/api/hooks'
import type { Role, Workspace } from '@/api/hooks'
import { ChoiceList } from '@/components/ChoiceList'
import { CopyField } from '@/components/CopyField'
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
import { isEmail } from '@/lib/validation'
import { peopleKeys } from './api'

type InviteRole = Exclude<Role, 'owner'>

interface InviteDialogProps {
  workspace: Workspace
  workspaceLabel: string
  open: boolean
  onOpenChange: (open: boolean) => void
}

export function InviteDialog({ workspace, workspaceLabel, open, onOpenChange }: InviteDialogProps) {
  // A new key per opening starts from an empty form.
  const [round, setRound] = useState(0)
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="flex max-h-[calc(100dvh-2rem)] w-130 flex-col">
        {open ? (
          <InviteForm
            key={round}
            workspace={workspace}
            workspaceLabel={workspaceLabel}
            onAnother={() => setRound((value) => value + 1)}
          />
        ) : null}
      </DialogContent>
    </Dialog>
  )
}

function InviteForm({
  workspace,
  workspaceLabel,
  onAnother,
}: {
  workspace: Workspace
  workspaceLabel: string
  onAnother: () => void
}) {
  const { t, i18n } = useTranslation('people')
  const { t: tCommon } = useTranslation()
  const queryClient = useQueryClient()
  const instance = useInstance()
  const levels = useLevels(workspace.id)
  const general = useDefaultProject(workspace.id)
  const [email, setEmail] = useState('')
  const [role, setRole] = useState<InviteRole>('editor')
  const [clearance, setClearance] = useState<number | null>(null)
  const [showErrors, setShowErrors] = useState(false)

  const allowed = (levels.data ?? []).filter((level) => level.rank <= workspace.clearance_rank)
  const fallback =
    allowed.find((level) => level.rank === general?.default_level_rank) ?? allowed[0] ?? null
  const chosenClearance = clearance ?? fallback?.rank ?? null

  const create = useMutation({
    mutationFn: (body: Schemas['InviteCreate']) =>
      unwrap(
        api.POST('/api/v1/workspaces/{workspace_id}/invites', {
          params: { path: { workspace_id: workspace.id } },
          body,
        }),
      ),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: peopleKeys.invites(workspace.id) }),
  })

  if (create.isSuccess) {
    const invite = create.data
    const link = `${window.location.origin}${paths.invite(invite.token)}`
    const date = new Intl.DateTimeFormat(i18n.language, { dateStyle: 'long' }).format(
      new Date(invite.expires_at),
    )
    return (
      <>
        <DialogHeader title={t('dialog.linkTitle')} />
        <DialogBody className="space-y-4">
          <DialogDescription>
            {t('dialog.linkLead', { email: invite.email, date })}
          </DialogDescription>
          <CopyField value={link} label={t('dialog.link')} />
          {instance.data?.services?.email ? null : (
            <p className="text-sm text-fg-subtle">{t('dialog.noEmail')}</p>
          )}
        </DialogBody>
        <DialogFooter>
          <Button onClick={onAnother}>{t('dialog.another')}</Button>
          <DialogClose asChild>
            <Button variant="primary">{t('dialog.done')}</Button>
          </DialogClose>
        </DialogFooter>
      </>
    )
  }

  const emailError = !showErrors
    ? undefined
    : !email.trim()
      ? t('dialog.emailRequired')
      : isEmail(email)
        ? undefined
        : t('dialog.emailInvalid')

  function submit(event: FormEvent) {
    event.preventDefault()
    setShowErrors(true)
    if (!isEmail(email) || chosenClearance === null) return
    create.mutate({ email: email.trim(), role, clearance_rank: chosenClearance, projects: [] })
  }

  return (
    <form onSubmit={submit} noValidate className="flex min-h-0 flex-col">
      <DialogHeader title={t('dialog.title', { workspace: workspaceLabel })} />
      <DialogBody className="min-h-0 space-y-5 overflow-y-auto">
        <DialogDescription>{t('dialog.lead')}</DialogDescription>
        {create.isError ? <FormAlert>{errorMessage(create.error)}</FormAlert> : null}
        <FormField label={t('dialog.email')} error={emailError}>
          <Input
            type="email"
            autoFocus
            autoComplete="off"
            placeholder={t('dialog.emailPlaceholder')}
            value={email}
            onChange={(event) => setEmail(event.target.value)}
          />
        </FormField>
        <ChoiceList<InviteRole>
          legend={t('dialog.role')}
          value={role}
          onValueChange={setRole}
          choices={(['viewer', 'editor', 'admin'] as const).map((value) => ({
            value,
            label: tCommon(`roles.${value}`),
            description: t(`dialog.${value}`),
          }))}
        />
        <FormField label={t('dialog.clearance')} help={t('dialog.clearanceHelp')}>
          {levels.isPending ? (
            <Skeleton className="h-(--control-md)" />
          ) : (
            <Select
              value={chosenClearance ?? ''}
              onChange={(event) => setClearance(Number(event.target.value))}
            >
              {allowed.map((level) => (
                <option key={level.id} value={level.rank}>
                  {levelName(level, tCommon)}
                </option>
              ))}
            </Select>
          )}
        </FormField>
      </DialogBody>
      <DialogFooter>
        <DialogClose asChild>
          <Button>{t('dialog.cancel')}</Button>
        </DialogClose>
        <Button
          type="submit"
          variant="primary"
          loading={create.isPending}
          disabled={chosenClearance === null}
        >
          {t('dialog.submit')}
        </Button>
      </DialogFooter>
    </form>
  )
}
