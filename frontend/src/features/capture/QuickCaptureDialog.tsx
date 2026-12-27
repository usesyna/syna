import { useTranslation } from 'react-i18next'
import { useNavigate } from 'react-router'
import { Button } from '@/components/ui/Button'
import {
  Dialog,
  DialogClose,
  DialogContent,
  DialogDescription,
  DialogHeader,
} from '@/components/ui/Dialog'
import { useToast } from '@/lib/toast'
import { CaptureForm } from './CaptureForm'
import type { Begin } from './events'
import { capturePaths } from './paths'

interface QuickCaptureDialogProps {
  open: boolean
  onOpenChange: (open: boolean) => void
  begin?: Begin | null
}

/** Keep something while doing something else: saved in one keystroke, filed whenever. */
export function QuickCaptureDialog({ open, onOpenChange, begin }: QuickCaptureDialogProps) {
  const { t } = useTranslation('capture')
  const { t: tCommon } = useTranslation()
  const navigate = useNavigate()
  const notify = useToast()
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="flex max-h-[calc(var(--screen)-2rem)] w-135 flex-col">
        {open ? (
          <>
            <DialogHeader title={t('dialog.title')} />
            <DialogDescription className="px-5 pt-1 text-sm text-fg-muted">
              {t('dialog.lead')}
            </DialogDescription>
            <CaptureForm
              begin={begin}
              secondary={
                <DialogClose asChild>
                  <Button>{tCommon('ui.cancel')}</Button>
                </DialogClose>
              }
              onWaiting={() => {
                onOpenChange(false)
                notify({ title: t('saved.waiting') })
              }}
              onSaved={(capture) => {
                onOpenChange(false)
                notify({
                  title: t('saved.title'),
                  action: capture
                    ? {
                        label: t('saved.fileNow'),
                        onClick: () => void navigate(capturePaths.file(capture.id)),
                      }
                    : undefined,
                })
              }}
            />
          </>
        ) : null}
      </DialogContent>
    </Dialog>
  )
}
