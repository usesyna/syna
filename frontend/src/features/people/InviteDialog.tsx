import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import type { FormEvent } from 'react'
import { useTranslation } from 'react-i18next'
import { api, unwrap } from '@/api/client'
import type { Schemas } from '@/api/client'
import { errorMessage } from '@/api/errors'
import { useInstance, useLevels, useProjects } from '@/api/hooks'
import type { Project, Role, Workspace } from '@/api/hooks'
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
import { Checkbox } from '@/components/ui/Checkbox'
import { FormField } from '@/components/ui/FormField'
import { Select, Textarea } from '@/components/ui/Input'
import { Skeleton } from '@/components/ui/Skeleton'
import { ServiceNotice } from '@/features/notices/ServiceNotice'
import { AccessSummary } from './AccessSummary'
import { peopleKeys } from './api'
import { MAX_BULK_INVITES, parseEmails } from './rules'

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
  const { t } = useTranslation('people')
  const { t: tCommon } = useTranslation()
  const queryClient = useQueryClient()
  const levels = useLevels(workspace.id)
  const projects = useProjects(workspace.id)
  const general = projects.data?.find((project) => project.is_default)
  const [emails, setEmails] = useState('')
  const [role, setRole] = useState<InviteRole>('editor')
  const [clearance, setClearance] = useState<number | null>(null)
  const [projectIds, setProjectIds] = useState<string[]>([])
  const [showErrors, setShowErrors] = useState(false)

  const allowed = (levels.data ?? []).filter((level) => level.rank <= workspace.clearance_rank)
  const fallback =
    allowed.find((level) => level.rank === general?.default_level_rank) ?? allowed[0] ?? null
  const chosenClearance = clearance ?? fallback?.rank ?? null
  const parsed = parseEmails(emails)
  // Projects open to the workspace are open to every member, and an admin opens them all:
  // only the private ones are a choice.
  const live = (projects.data ?? []).filter((project) => !project.archived)
  const isOpen = (project: Project) => role === 'admin' || project.visibility === 'workspace'
  const sees = (project: Project) => isOpen(project) || projectIds.includes(project.id)

  const create = useMutation({
    mutationFn: (body: Schemas['InviteBulkCreate']) =>
      unwrap(
        api.POST('/api/v1/workspaces/{workspace_id}/invites/bulk', {
          params: { path: { workspace_id: workspace.id } },
          body,
        }),
      ),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: peopleKeys.invites(workspace.id) }),
  })

  if (create.isSuccess) {
    return <InviteResult result={create.data} onAnother={onAnother} />
  }

  const emailError = !showErrors
    ? undefined
    : parsed.valid.length === 0 && parsed.invalid.length === 0
      ? t('dialog.emailRequired')
      : parsed.invalid.length > 0
        ? t('dialog.emailInvalidSome', {
            count: parsed.invalid.length,
            emails: parsed.invalid.join(', '),
          })
        : parsed.valid.length > MAX_BULK_INVITES
          ? t('dialog.tooMany', { count: MAX_BULK_INVITES })
          : undefined

  function submit(event: FormEvent) {
    event.preventDefault()
    setShowErrors(true)
    if (
      parsed.valid.length === 0 ||
      parsed.invalid.length > 0 ||
      parsed.valid.length > MAX_BULK_INVITES ||
      chosenClearance === null
    ) {
      return
    }
    create.mutate({
      emails: parsed.valid,
      role,
      clearance_rank: chosenClearance,
      projects: role === 'admin' ? [] : projectIds.map((project_id) => ({ project_id })),
    })
  }

  function toggleProject(id: string, checked: boolean) {
    setProjectIds((current) => (checked ? [...current, id] : current.filter((item) => item !== id)))
  }

  return (
    <form onSubmit={submit} noValidate className="flex min-h-0 flex-col">
      <DialogHeader title={t('dialog.title', { workspace: workspaceLabel })} />
      <DialogBody className="min-h-0 space-y-5 overflow-y-auto">
        <DialogDescription>{t('dialog.lead')}</DialogDescription>
        <ServiceNotice kind="email.invite" workspace={workspace} />
        {create.isError ? <FormAlert>{errorMessage(create.error)}</FormAlert> : null}
        <FormField label={t('dialog.emails')} help={t('dialog.emailsHelp')} error={emailError}>
          <Textarea
            autoFocus
            rows={3}
            autoComplete="off"
            spellCheck={false}
            placeholder={t('dialog.emailPlaceholder')}
            value={emails}
            onChange={(event) => setEmails(event.target.value)}
          />
        </FormField>
        <ChoiceList<InviteRole>
          legend={t('dialog.role')}
          value={role}
          onValueChange={setRole}
          choices={(['viewer', 'editor', 'admin'] as const).map((value) => ({
            value,
            label: t(`can.${value}`),
            description: t(`canHelp.${value}`),
          }))}
        />
        {live.length > 0 ? (
          <fieldset className="grid gap-2">
            <legend className="mb-1.5 text-sm font-semibold">{t('dialog.projects')}</legend>
            <div className="grid max-h-52 gap-2 overflow-y-auto rounded-md border border-border p-3">
              {live.map((project) => (
                <div key={project.id} className="flex items-center justify-between gap-3">
                  <Checkbox
                    label={project.name}
                    checked={sees(project)}
                    disabled={isOpen(project)}
                    onCheckedChange={(checked) => toggleProject(project.id, checked === true)}
                  />
                  <span className="shrink-0 text-xs text-fg-subtle">
                    {project.visibility === 'workspace'
                      ? t('dialog.openToAll')
                      : role === 'admin'
                        ? t('dialog.openToAdmins')
                        : t('dialog.private')}
                  </span>
                </div>
              ))}
            </div>
          </fieldset>
        ) : null}
        <details>
          <summary className="cursor-pointer text-sm font-semibold text-fg-muted">
            {t('dialog.advanced')}
          </summary>
          <div className="mt-3">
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
          </div>
        </details>
      </DialogBody>
      {chosenClearance !== null && projects.isSuccess ? (
        // Always in sight, also while the choices above scroll.
        <div className="border-t border-border px-5 py-3">
          <AccessSummary
            role={role}
            clearanceRank={chosenClearance}
            levels={levels.data ?? []}
            projects={projects.data.map((project) => ({
              // Out of the lists, yet still read and found in search.
              name: project.archived ? t('summary.archived', { name: project.name }) : project.name,
              role: sees(project) ? role : null,
            }))}
          />
        </div>
      ) : null}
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
          {parsed.valid.length > 1
            ? t('dialog.submitMany', { count: parsed.valid.length })
            : t('dialog.submit')}
        </Button>
      </DialogFooter>
    </form>
  )
}

function InviteResult({
  result,
  onAnother,
}: {
  result: Schemas['InviteBulkResult']
  onAnother: () => void
}) {
  const { t, i18n } = useTranslation('people')
  const instance = useInstance()
  const first = result.invites[0]
  const date = first
    ? new Intl.DateTimeFormat(i18n.language, { dateStyle: 'long' }).format(
        new Date(first.expires_at),
      )
    : ''
  return (
    <>
      <DialogHeader
        title={
          result.invites.length === 0
            ? t('dialog.noneCreated')
            : t('dialog.linkTitle', { count: result.invites.length })
        }
      />
      <DialogBody className="min-h-0 space-y-4 overflow-y-auto">
        {first ? (
          <DialogDescription>
            {result.invites.length === 1
              ? t('dialog.linkLead', { email: first.email, date })
              : t('dialog.linksLead', { date })}
          </DialogDescription>
        ) : null}
        {result.invites.map((invite) => (
          <CopyField
            key={invite.id}
            value={invite.link}
            label={result.invites.length === 1 ? t('dialog.link') : invite.email}
          />
        ))}
        {result.skipped.length > 0 ? (
          <p className="text-sm">
            {t('dialog.skipped', {
              count: result.skipped.length,
              emails: result.skipped.map((item) => item.email).join(', '),
            })}
          </p>
        ) : null}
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
