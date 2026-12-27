import { X } from 'lucide-react'
import { Dialog as DialogPrimitive } from 'radix-ui'
import type { ComponentProps, ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { cn } from '@/lib/cn'
import { IconButton } from './Button'
import { useMenuReturnFocus } from './DropdownMenu'
import { ModalLayer } from './layer'

/** The flat veil behind modal glass: fades in, never blurred. */
export const veilClasses =
  'veil fixed inset-0 z-(--z-modal) data-[state=open]:anim-fade data-[state=closed]:anim-fade-out'

export const Dialog = DialogPrimitive.Root
export const DialogTrigger = DialogPrimitive.Trigger
export const DialogClose = DialogPrimitive.Close

interface DialogContentProps extends ComponentProps<typeof DialogPrimitive.Content> {
  /** Renders into this element instead of the document body. */
  container?: HTMLElement | null
}

export function DialogContent({
  className,
  container,
  children,
  onCloseAutoFocus,
  ...props
}: DialogContentProps) {
  // Opened from a menu item, the dialog gives the focus back to the menu's button.
  const returnFocus = useMenuReturnFocus()
  return (
    <DialogPrimitive.Portal container={container}>
      <DialogPrimitive.Overlay className={veilClasses} />
      <DialogPrimitive.Content
        className={cn(
          'fixed top-(--screen-middle) left-1/2 z-(--z-modal) w-120 max-w-[calc(100vw-2rem)] -translate-x-1/2 -translate-y-1/2',
          'glass-modal overflow-hidden rounded-xl text-fg outline-none',
          'data-[state=open]:anim-rise data-[state=closed]:anim-exit',
          // On a small screen, more so with the keyboard open, any dialog can be taller than the screen.
          'fit-dialog phone:overflow-y-auto narrow:overflow-y-auto',
          className,
        )}
        onCloseAutoFocus={(event) => {
          onCloseAutoFocus?.(event)
          returnFocus?.()
        }}
        {...props}
      >
        <ModalLayer>{children}</ModalLayer>
      </DialogPrimitive.Content>
    </DialogPrimitive.Portal>
  )
}

interface DialogHeaderProps {
  title: ReactNode
  /** Hide the close button only when the dialog requires a choice in the footer. */
  closable?: boolean
  className?: string
}

export function DialogHeader({ title, closable = true, className }: DialogHeaderProps) {
  const { t } = useTranslation()
  return (
    <div className={cn('flex items-start gap-3 px-5 pt-5', className)}>
      <DialogPrimitive.Title className="flex-1 font-display text-xl leading-tight font-semibold tracking-heading">
        {title}
      </DialogPrimitive.Title>
      {closable ? (
        <DialogPrimitive.Close asChild>
          <IconButton
            label={t('ui.close')}
            tooltip={false}
            icon={<X aria-hidden />}
            className="-mt-1 -mr-2"
          />
        </DialogPrimitive.Close>
      ) : null}
    </div>
  )
}

export function DialogBody({ className, ...props }: ComponentProps<'div'>) {
  return <div className={cn('space-y-3 px-5 pt-3 pb-5 text-fg-muted', className)} {...props} />
}

export function DialogDescription({
  className,
  ...props
}: ComponentProps<typeof DialogPrimitive.Description>) {
  return <DialogPrimitive.Description className={className} {...props} />
}

export function DialogFooter({ className, ...props }: ComponentProps<'div'>) {
  return (
    <div
      className={cn(
        'flex flex-wrap justify-end gap-2 border-t border-glass-divider bg-glass-hover px-5 py-3',
        className,
      )}
      {...props}
    />
  )
}
