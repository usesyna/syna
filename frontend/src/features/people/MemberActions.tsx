import { useMutation, useQueryClient } from '@tanstack/react-query'
import { Ellipsis, LogOut, PauseCircle, PlayCircle, ShieldCheck, UserMinus } from 'lucide-react'
import { useState } from 'react'
import type { FormEvent } from 'react'
import { useTranslation } from 'react-i18next'
import { useNavigate } from 'react-router'
import { api, unwrap } from '@/api/client'
import type { Schemas } from '@/api/client'
import { errorMessage } from '@/api/errors'
import { queryKeys, useLevels } from '@/api/hooks'
import type { Role, Workspace } from '@/api/hooks'
import { ChoiceList } from '@/components/ChoiceList'
import { ConfirmDialog } from '@/components/ConfirmDialog'
import { FormAlert } from '@/components/FormAlert'
import { levelName } from '@/components/LevelTag'
import { Button, IconButton } from '@/components/ui/Button'
import {
  Dialog,
  DialogBody,
  DialogClose,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
} from '@/components/ui/Dialog'
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from '@/components/ui/DropdownMenu'
import { FormField } from '@/components/ui/FormField'
import { Select } from '@/components/ui/Input'
import { paths } from '@/lib/paths'
import { useToast } from '@/lib/toast'
import { useAccess } from '@/features/settings/api'
import { AccessSummary } from './AccessSummary'
import { peopleKeys } from './api'
import type { Member } from './api'
import { canManage, grantableRoles, isLastOwner } from './rules'

type Dialogs = 'edit' | 'suspend' | 'reactivate' | 'remove' | null

interface MemberActionsProps {
  workspace: Workspace
  member: Member
  members: Member[]
  isSelf: boolean
}

/** The menu of a member row: role and clearance, suspension, removal (or leaving, for yourself). */
export function MemberActions({ workspace, member, members, isSelf }: MemberActionsProps) {
  const { t } = useTranslation('people')
  const [open, setOpen] = useState<Dialogs>(null)
  if (!canManage(workspace.role, member)) return null
  const lastOwner = isLastOwner(member, members)

  return (
    <>
      <DropdownMenu>
        <DropdownMenuTrigger asChild>
          <IconButton
            label={t('actions.label', { name: member.name })}
            icon={<Ellipsis aria-hidden />}
          />
        </DropdownMenuTrigger>
        <DropdownMenuContent align="end">
          <DropdownMenuItem icon={<ShieldCheck aria-hidden />} onSelect={() => setOpen('edit')}>
            {isSelf ? t('actions.editSelf') : t('actions.edit')}
          </DropdownMenuItem>
          {isSelf ? null : member.status === 'active' ? (
            <DropdownMenuItem
              icon={<PauseCircle aria-hidden />}
              disabled={lastOwner}
              onSelect={() => setOpen('suspend')}
            >
              {t('actions.suspend')}
            </DropdownMenuItem>
          ) : (
            <DropdownMenuItem
              icon={<PlayCircle aria-hidden />}
              onSelect={() => setOpen('reactivate')}
            >
              {t('actions.reactivate')}
            </DropdownMenuItem>
          )}
          <DropdownMenuSeparator />
          <DropdownMenuItem
            icon={isSelf ? <LogOut aria-hidden /> : <UserMinus aria-hidden />}
            disabled={lastOwner}
            onSelect={() => setOpen('remove')}
          >
            {isSelf ? t('actions.leave') : t('actions.remove')}
          </DropdownMenuItem>
          {lastOwner ? (
            <p className="max-w-60 px-2 pt-1 pb-1.5 text-xs leading-snug text-fg-subtle">
              {isSelf ? t('actions.lastOwnerSelf') : t('actions.lastOwner')}
            </p>
          ) : null}
        </DropdownMenuContent>
      </DropdownMenu>

      <Dialog open={open === 'edit'} onOpenChange={(value) => !value && setOpen(null)}>
        <DialogContent className="flex max-h-[calc(100dvh-2rem)] w-130 flex-col">
          {open === 'edit' ? (
            <EditMemberForm
              workspace={workspace}
              member={member}
              lastOwner={lastOwner}
              isSelf={isSelf}
              onDone={() => setOpen(null)}
            />
          ) : null}
        </DialogContent>
      </Dialog>
      <StatusDialog
        workspace={workspace}
        member={member}
        to={open === 'suspend' ? 'suspended' : open === 'reactivate' ? 'active' : null}
        onClose={() => setOpen(null)}
      />
      <RemoveDialog
        workspace={workspace}
        member={member}
        isSelf={isSelf}
        open={open === 'remove'}
        onClose={() => setOpen(null)}
      />
    </>
  )
}

function useUpdateMember(workspace: Workspace, member: Member) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (body: Schemas['MemberUpdate']) =>
      unwrap(
        api.PATCH('/api/v1/workspaces/{workspace_id}/members/{user_id}', {
          params: { path: { workspace_id: workspace.id, user_id: member.user_id } },
          body,
        }),
      ),
    onSuccess: () =>
      Promise.all([
        queryClient.invalidateQueries({ queryKey: peopleKeys.members(workspace.id) }),
        queryClient.invalidateQueries({ queryKey: ['workspaces', workspace.id, 'access'] }),
        queryClient.invalidateQueries({ queryKey: queryKeys.me }),
      ]),
  })
}

function EditMemberForm({
  workspace,
  member,
  lastOwner,
  isSelf,
  onDone,
}: {
  workspace: Workspace
  member: Member
  lastOwner: boolean
  isSelf: boolean
  onDone: () => void
}) {
  const { t } = useTranslation('people')
  const { t: tCommon } = useTranslation()
  const notify = useToast()
  const levels = useLevels(workspace.id)
  const update = useUpdateMember(workspace, member)
  const [role, setRole] = useState<Role>(member.role)
  const [picked, setClearance] = useState(member.clearance_rank)

  // Nobody grants a clearance above their own; a current one above it stays shown.
  const options = (levels.data ?? []).filter(
    (level) => level.rank <= workspace.clearance_rank || level.rank === member.clearance_rank,
  )
  // An owner reads everything: who stops being one starts from the highest level there is.
  const clearance =
    member.role === 'owner' && !options.some((level) => level.rank === picked)
      ? Math.max(0, ...options.map((level) => level.rank))
      : picked
  const roles = grantableRoles(workspace.role)
  const access = useAccess(workspace.id)
  const all = access.data?.projects ?? []
  const reached = access.data?.members.find((item) => item.user_id === member.user_id)?.projects
  // An owner or an admin opens every project. Anyone else opens those of the whole workspace
  // and the ones they were added to, with the role they were given there.
  const roleIn = (project: (typeof all)[number]): Role | null => {
    if (role === 'owner' || role === 'admin') return role
    const grant = reached?.find((item) => item.project_id === project.id)
    if (project.visibility !== 'workspace' && !grant?.added) return null
    return grant?.own_role ?? role
  }
  const roleChanged = role !== member.role
  const clearanceChanged = role !== 'owner' && clearance !== member.clearance_rank

  function submit(event: FormEvent) {
    event.preventDefault()
    if (!roleChanged && !clearanceChanged) return onDone()
    update.mutate(
      {
        role: roleChanged ? role : undefined,
        clearance_rank: clearanceChanged ? clearance : undefined,
      },
      {
        onSuccess: () => {
          notify({ title: t('edit.saved', { name: member.name }) })
          onDone()
        },
      },
    )
  }

  return (
    <form onSubmit={submit} noValidate className="flex min-h-0 flex-col">
      <DialogHeader title={isSelf ? t('edit.titleSelf') : t('edit.title', { name: member.name })} />
      <DialogBody className="min-h-0 space-y-5 overflow-y-auto">
        <DialogDescription>{t('edit.lead')}</DialogDescription>
        {update.isError ? <FormAlert>{errorMessage(update.error)}</FormAlert> : null}
        {lastOwner ? (
          <p className="text-sm">{isSelf ? t('actions.lastOwnerSelf') : t('actions.lastOwner')}</p>
        ) : (
          <ChoiceList<Role>
            legend={t('edit.role')}
            value={role}
            onValueChange={setRole}
            choices={roles.map((value) => ({
              value,
              label: tCommon(`roles.${value}`),
              description: t(`roleHelp.${value}`),
            }))}
          />
        )}
        {role === 'owner' ? (
          <p className="text-sm">{t('edit.ownerSeesAll')}</p>
        ) : (
          <FormField label={t('edit.clearance')} help={t('edit.clearanceHelp')}>
            <Select
              value={clearance}
              onChange={(event) => setClearance(Number(event.target.value))}
            >
              {options.map((level) => (
                <option
                  key={level.id}
                  value={level.rank}
                  disabled={level.rank > workspace.clearance_rank}
                >
                  {level.rank > workspace.clearance_rank
                    ? t('edit.aboveYours', { level: levelName(level, tCommon) })
                    : levelName(level, tCommon)}
                </option>
              ))}
            </Select>
          </FormField>
        )}
        {access.isSuccess && member.status === 'active' ? (
          <AccessSummary
            role={role}
            clearanceRank={clearance}
            levels={levels.data ?? []}
            projects={all.map((project) => ({ name: project.name, role: roleIn(project) }))}
          />
        ) : null}
      </DialogBody>
      <DialogFooter>
        <DialogClose asChild>
          <Button>{t('dialog.cancel')}</Button>
        </DialogClose>
        <Button type="submit" variant="primary" loading={update.isPending}>
          {t('edit.save')}
        </Button>
      </DialogFooter>
    </form>
  )
}

function StatusDialog({
  workspace,
  member,
  to,
  onClose,
}: {
  workspace: Workspace
  member: Member
  to: 'suspended' | 'active' | null
  onClose: () => void
}) {
  const { t } = useTranslation('people')
  const notify = useToast()
  const update = useUpdateMember(workspace, member)
  const suspend = to === 'suspended'
  return (
    <ConfirmDialog
      open={to !== null}
      onOpenChange={(open) => {
        if (!open) {
          update.reset()
          onClose()
        }
      }}
      title={
        suspend
          ? t('suspend.title', { name: member.name })
          : t('reactivate.title', { name: member.name })
      }
      confirmLabel={suspend ? t('suspend.confirm') : t('reactivate.confirm')}
      destructive={suspend}
      pending={update.isPending}
      error={update.isError ? update.error : undefined}
      onConfirm={() =>
        to &&
        update.mutate(
          { status: to },
          {
            onSuccess: () => {
              notify({
                title: suspend
                  ? t('suspend.done', { name: member.name })
                  : t('reactivate.done', { name: member.name }),
              })
              onClose()
            },
          },
        )
      }
    >
      <p>
        {suspend
          ? t('suspend.body', { name: member.name })
          : t('reactivate.body', { name: member.name })}
      </p>
    </ConfirmDialog>
  )
}

function RemoveDialog({
  workspace,
  member,
  isSelf,
  open,
  onClose,
}: {
  workspace: Workspace
  member: Member
  isSelf: boolean
  open: boolean
  onClose: () => void
}) {
  const { t } = useTranslation('people')
  const queryClient = useQueryClient()
  const navigate = useNavigate()
  const notify = useToast()
  const remove = useMutation({
    mutationFn: () =>
      unwrap(
        api.DELETE('/api/v1/workspaces/{workspace_id}/members/{user_id}', {
          params: { path: { workspace_id: workspace.id, user_id: member.user_id } },
        }),
      ),
    onSuccess: async () => {
      onClose()
      if (isSelf) {
        await queryClient.invalidateQueries({ queryKey: queryKeys.me })
        notify({ title: t('leave.done', { workspace: workspace.name }) })
        void navigate(paths.root)
        return
      }
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: peopleKeys.members(workspace.id) }),
        queryClient.invalidateQueries({ queryKey: ['workspaces', workspace.id, 'access'] }),
      ])
      notify({ title: t('remove.done', { name: member.name }) })
    },
  })
  return (
    <ConfirmDialog
      open={open}
      onOpenChange={(value) => {
        if (!value) {
          remove.reset()
          onClose()
        }
      }}
      title={
        isSelf
          ? t('leave.title', { workspace: workspace.name })
          : t('remove.title', { name: member.name })
      }
      confirmLabel={isSelf ? t('leave.confirm') : t('remove.confirm')}
      destructive
      pending={remove.isPending}
      error={remove.isError ? remove.error : undefined}
      onConfirm={() => remove.mutate()}
    >
      <p>
        {isSelf
          ? t('leave.body', { workspace: workspace.name })
          : t('remove.body', { name: member.name })}
      </p>
    </ConfirmDialog>
  )
}
