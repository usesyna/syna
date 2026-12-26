import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { errorMessage } from '@/api/errors'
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

interface ConfirmDialogProps {
  open: boolean
  onOpenChange: (open: boolean) => void
  title: ReactNode
  /** What happens once confirmed, in plain words. */
  children: ReactNode
  confirmLabel: ReactNode
  /** The way out, when "Cancel" is not the right word. */
  cancelLabel?: ReactNode
  onConfirm: () => void
  /** Red confirm button, for what cannot be undone or cuts someone's access. */
  destructive?: boolean
  pending?: boolean
  /** Something is still to be chosen above. */
  disabled?: boolean
  /** The refusal of the last attempt, shown above the buttons. */
  error?: unknown
}

/** Asks before an action, with its consequence spelled out. */
export function ConfirmDialog({
  open,
  onOpenChange,
  title,
  children,
  confirmLabel,
  cancelLabel,
  onConfirm,
  destructive = false,
  pending = false,
  disabled = false,
  error,
}: ConfirmDialogProps) {
  const { t } = useTranslation()
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="w-120">
        <DialogHeader title={title} />
        <DialogBody>
          <DialogDescription asChild>
            <div className="space-y-2">{children}</div>
          </DialogDescription>
          {error ? <FormAlert>{errorMessage(error)}</FormAlert> : null}
        </DialogBody>
        <DialogFooter>
          <DialogClose asChild>
            <Button>{cancelLabel ?? t('ui.cancel')}</Button>
          </DialogClose>
          <Button
            variant={destructive ? 'destructive' : 'primary'}
            loading={pending}
            disabled={disabled}
            onClick={onConfirm}
          >
            {confirmLabel}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
