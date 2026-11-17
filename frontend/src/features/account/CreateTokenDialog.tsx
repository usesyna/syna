import { TriangleAlert } from 'lucide-react'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { useWorkspaces } from '@/api/hooks'
import { CopyField } from '@/components/CopyField'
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
import { lastWorkspace } from '@/lib/paths'
import { TokenForm } from './TokenForm'
import type { CreatedToken } from './TokenForm'

interface CreateTokenDialogProps {
  open: boolean
  onOpenChange: (open: boolean) => void
}

export function CreateTokenDialog({ open, onOpenChange }: CreateTokenDialogProps) {
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="flex max-h-[calc(100dvh-2rem)] w-130 flex-col">
        {open ? <CreateTokenBody /> : null}
      </DialogContent>
    </Dialog>
  )
}

function CreateTokenBody() {
  const { t } = useTranslation('account')
  const workspaces = useWorkspaces()
  const [created, setCreated] = useState<CreatedToken | null>(null)

  if (created) {
    return (
      <>
        <DialogHeader title={t('create.createdTitle')} closable={false} />
        <DialogBody className="space-y-4">
          <SecretShownOnce token={created} inDialog />
        </DialogBody>
        <DialogFooter>
          <DialogClose asChild>
            <Button variant="primary">{t('create.done')}</Button>
          </DialogClose>
        </DialogFooter>
      </>
    )
  }

  // Narrow by default: the workspace the person was last in, not everything they can reach.
  const start = workspaces.find((item) => item.slug === lastWorkspace()) ?? workspaces[0]
  return <TokenForm layout="dialog" workspaceId={start?.id} onCreated={setCreated} />
}

/** The secret, with the warning that this is the only time it is shown. */
export function SecretShownOnce({
  token,
  inDialog = false,
}: {
  token: CreatedToken
  inDialog?: boolean
}) {
  const { t } = useTranslation('account')
  const warning =
    'flex items-start gap-2 rounded-md bg-warning-soft px-3 py-2.5 text-sm text-warning-text'
  const lead = (
    <>
      <TriangleAlert aria-hidden className="mt-px shrink-0" />
      {t('create.createdLead')}
    </>
  )
  return (
    <div className="grid gap-3">
      {inDialog ? (
        <DialogDescription className={warning}>{lead}</DialogDescription>
      ) : (
        <p className={warning}>{lead}</p>
      )}
      <CopyField value={token.token} label={t('create.tokenLabel')} />
      <p className="text-sm text-fg-subtle">{t('create.usage')}</p>
    </div>
  )
}
