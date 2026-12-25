import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { api, unwrap } from '@/api/client'
import { errorMessage } from '@/api/errors'
import { CopyField } from '@/components/CopyField'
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
import { useCurrentWorkspace } from '@/features/shell/WorkspaceContext'
import { formatDate } from '@/lib/format'
import { useToast } from '@/lib/toast'
import { peopleKeys } from './api'
import type { Invite } from './api'

interface RegenerateDialogProps {
  invite: Invite | null
  onClose: () => void
}

/** Replaces the link of a pending invitation, after saying that the old one stops working. */
export function RegenerateDialog({ invite, onClose }: RegenerateDialogProps) {
  return (
    <Dialog open={invite !== null} onOpenChange={(open) => !open && onClose()}>
      <DialogContent>
        {invite ? <RegenerateForm invite={invite} onClose={onClose} /> : null}
      </DialogContent>
    </Dialog>
  )
}

function RegenerateForm({ invite, onClose }: { invite: Invite; onClose: () => void }) {
  const { t, i18n } = useTranslation('people')
  const workspace = useCurrentWorkspace()
  const { t: tSettings } = useTranslation('settings')
  const queryClient = useQueryClient()
  const notify = useToast()
  const regenerate = useMutation({
    mutationFn: () =>
      unwrap(
        api.POST('/api/v1/workspaces/{workspace_id}/invites/{invite_id}/regenerate', {
          params: { path: { workspace_id: workspace.id, invite_id: invite.id } },
        }),
      ),
    onSuccess: async (created) => {
      void queryClient.invalidateQueries({ queryKey: peopleKeys.invites(workspace.id) })
      try {
        await navigator.clipboard.writeText(created.link)
      } catch {
        // The link is shown only now: it stays on screen to be copied by hand.
        return
      }
      const time = Date.parse(created.expires_at) - Date.now()
      notify({
        title: tSettings('wsPeople.invites.linkCopied', { days: Math.round(time / 86_400_000) }),
      })
      onClose()
    },
  })

  if (regenerate.isSuccess) {
    const date = formatDate(regenerate.data.expires_at, i18n.language)
    return (
      <>
        <DialogHeader title={t('regenerate.doneTitle')} />
        <DialogBody className="space-y-3">
          <DialogDescription>
            {t('regenerate.doneLead', { email: invite.email, date })}
          </DialogDescription>
          <CopyField value={regenerate.data.link} label={t('dialog.link')} />
        </DialogBody>
        <DialogFooter>
          <Button variant="primary" onClick={onClose}>
            {t('dialog.done')}
          </Button>
        </DialogFooter>
      </>
    )
  }

  return (
    <>
      <DialogHeader title={t('regenerate.title', { email: invite.email })} />
      <DialogBody className="space-y-3">
        <DialogDescription>{t('regenerate.body')}</DialogDescription>
        {regenerate.isError ? <FormAlert>{errorMessage(regenerate.error)}</FormAlert> : null}
      </DialogBody>
      <DialogFooter>
        <DialogClose asChild>
          <Button>{t('dialog.cancel')}</Button>
        </DialogClose>
        <Button
          variant="primary"
          loading={regenerate.isPending}
          onClick={() => regenerate.mutate()}
        >
          {t('regenerate.confirm')}
        </Button>
      </DialogFooter>
    </>
  )
}
