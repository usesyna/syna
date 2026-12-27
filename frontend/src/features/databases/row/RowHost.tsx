import { Dialog as DialogPrimitive } from 'radix-ui'
import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { veilClasses } from '@/components/ui/Dialog'
import { ModalLayer } from '@/components/ui/layer'
import { RowDock } from './RowDock'
import { leaveRowEditor } from './navigation'

export function RowHost({
  mode,
  userId,
  onClose,
  children,
}: {
  mode: 'side' | 'center'
  userId: string
  onClose: () => void
  children: ReactNode
}) {
  const { t } = useTranslation('databases')
  if (mode === 'side') return <RowDock userId={userId}>{children}</RowDock>
  return (
    <DialogPrimitive.Root open onOpenChange={(open) => !open && onClose()}>
      <DialogPrimitive.Portal>
        <DialogPrimitive.Overlay className={veilClasses} />
        <DialogPrimitive.Content
          data-row-dialog=""
          aria-describedby={undefined}
          className="paper fixed inset-x-4 top-[calc(--spacing(12)+var(--safe-top))] bottom-[calc(--spacing(12)+max(var(--safe-bottom),var(--keyboard)))] z-(--z-modal) mx-auto flex max-w-[900px] min-w-0 flex-col overflow-hidden rounded-xl outline-none data-[state=open]:anim-fade"
          onOpenAutoFocus={(event) => {
            event.preventDefault()
            if (event.currentTarget instanceof HTMLElement) {
              event.currentTarget.focus({ preventScroll: true })
            }
          }}
          onEscapeKeyDown={leaveRowEditor}
          onCloseAutoFocus={(event) => event.preventDefault()}
        >
          <DialogPrimitive.Title className="sr-only">{t('row.open')}</DialogPrimitive.Title>
          <ModalLayer>{children}</ModalLayer>
        </DialogPrimitive.Content>
      </DialogPrimitive.Portal>
    </DialogPrimitive.Root>
  )
}
