import { Pencil, Plus, Trash2 } from 'lucide-react'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { errorMessage } from '@/api/errors'
import { isAdminRole } from '@/api/hooks'
import { ConfirmDialog } from '@/components/ConfirmDialog'
import { FormAlert } from '@/components/FormAlert'
import { ListLoading } from '@/components/ListLoading'
import { LoadError } from '@/components/LoadError'
import { Button, IconButton } from '@/components/ui/Button'
import {
  Dialog,
  DialogBody,
  DialogClose,
  DialogContent,
  DialogFooter,
  DialogHeader,
} from '@/components/ui/Dialog'
import { EmptyState } from '@/components/ui/EmptyState'
import { FormField } from '@/components/ui/FormField'
import { Input } from '@/components/ui/Input'
import { SettingsPage } from '@/features/settings/SettingsPage'
import { useCurrentWorkspace } from '@/features/shell/WorkspaceContext'
import { useToast } from '@/lib/toast'
import { useDeleteMentionGroup, useMentionGroups, useSaveMentionGroup } from '../groups'
import type { MentionGroup } from '../groups'
import { usePeopleDirectory } from '../people'
import { PeoplePicker } from './PeoplePicker'

/** Workspace settings, Groups: who is reached by `@design` and the like. */
export function MentionGroupsPage() {
  const { t } = useTranslation('conversations')
  const workspace = useCurrentWorkspace()
  const people = usePeopleDirectory()
  const groups = useMentionGroups()
  const notify = useToast()
  const remove = useDeleteMentionGroup(workspace.id)
  const admin = isAdminRole(workspace.role)
  const [editing, setEditing] = useState<MentionGroup | 'new' | null>(null)
  const [deleting, setDeleting] = useState<MentionGroup | null>(null)
  const add = (
    <Button variant="primary" className="justify-self-start" onClick={() => setEditing('new')}>
      <Plus aria-hidden />
      {t('groups.new')}
    </Button>
  )
  return (
    <SettingsPage title={t('groups.title')} lead={t('groups.lead')}>
      <div className="grid max-w-160 gap-6">
        {groups.isPending ? (
          <ListLoading rows={3} />
        ) : groups.isError ? (
          <LoadError
            error={groups.error}
            onRetry={() => void groups.refetch()}
            className="p-0 sm:p-0"
          />
        ) : groups.data.length === 0 ? (
          <EmptyState
            title={t('groups.emptyTitle')}
            description={t(admin ? 'groups.emptyBody' : 'groups.emptyMember')}
            actions={admin ? add : undefined}
          />
        ) : (
          <>
            {admin ? add : null}
            <ul
              aria-label={t('groups.title')}
              className="divide-y divide-border border-y border-border"
            >
              {groups.data.map((group) => (
                <li key={group.id} className="flex items-center gap-3 py-3">
                  <span className="min-w-0 flex-1 leading-snug">
                    <span className="block truncate font-medium">@{group.name}</span>
                    <span className="block truncate text-sm text-fg-muted">
                      {group.member_ids
                        .map((id) => people.name(id) ?? t('people.someone'))
                        .join(', ') || t('groups.nobody')}
                    </span>
                  </span>
                  {admin ? (
                    <>
                      <IconButton
                        label={t('groups.editNamed', { name: group.name })}
                        icon={<Pencil aria-hidden />}
                        onClick={() => setEditing(group)}
                      />
                      <IconButton
                        label={t('groups.deleteNamed', { name: group.name })}
                        icon={<Trash2 aria-hidden />}
                        onClick={() => setDeleting(group)}
                      />
                    </>
                  ) : null}
                </li>
              ))}
            </ul>
          </>
        )}
      </div>
      {editing ? (
        <GroupDialog
          workspaceId={workspace.id}
          group={editing === 'new' ? null : editing}
          onClose={() => setEditing(null)}
        />
      ) : null}
      <ConfirmDialog
        open={deleting !== null}
        onOpenChange={(open) => !open && setDeleting(null)}
        title={t('groups.deleteTitle', { name: deleting?.name })}
        confirmLabel={t('groups.delete')}
        destructive
        onConfirm={() => {
          const group = deleting!
          setDeleting(null)
          remove.mutate(group.id, {
            onError: (error) => notify({ tone: 'error', title: errorMessage(error) }),
          })
        }}
      >
        <p>{t('groups.deleteBody')}</p>
      </ConfirmDialog>
    </SettingsPage>
  )
}

function GroupDialog({
  workspaceId,
  group,
  onClose,
}: {
  workspaceId: string
  group: MentionGroup | null
  onClose: () => void
}) {
  const { t } = useTranslation('conversations')
  const { t: common } = useTranslation()
  const people = usePeopleDirectory()
  const save = useSaveMentionGroup(workspaceId, group?.id ?? null)
  const [name, setName] = useState(group?.name ?? '')
  const [chosen, setChosen] = useState<string[]>(group?.member_ids ?? [])
  return (
    <Dialog open onOpenChange={(open) => !open && onClose()}>
      <DialogContent className="w-110" aria-describedby={undefined}>
        <form
          onSubmit={(event) => {
            event.preventDefault()
            if (name.trim() && !save.isPending)
              save.mutate({ name, member_ids: chosen }, { onSuccess: onClose })
          }}
        >
          <DialogHeader title={t(group ? 'groups.edit' : 'groups.new')} />
          <DialogBody className="grid gap-4">
            {save.isError ? <FormAlert>{errorMessage(save.error)}</FormAlert> : null}
            <FormField label={t('groups.name')} help={t('groups.nameHelp')}>
              <Input
                autoFocus
                required
                value={name}
                maxLength={48}
                onChange={(event) => setName(event.target.value)}
              />
            </FormField>
            <div className="grid gap-1.5">
              <p className="text-sm font-medium">{t('groups.people', { count: chosen.length })}</p>
              <PeoplePicker
                people={people}
                selected={chosen}
                autoFocus={false}
                label={t('groups.choose')}
                onToggle={(id) =>
                  setChosen(
                    chosen.includes(id) ? chosen.filter((item) => item !== id) : [...chosen, id],
                  )
                }
              />
            </div>
          </DialogBody>
          <DialogFooter>
            <DialogClose asChild>
              <Button variant="ghost">{common('ui.cancel')}</Button>
            </DialogClose>
            <Button
              type="submit"
              variant="primary"
              disabled={!name.trim()}
              loading={save.isPending}
            >
              {t('groups.save')}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  )
}
