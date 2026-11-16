import { X } from 'lucide-react'
import { Dialog as DialogPrimitive } from 'radix-ui'
import type { ComponentProps, ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { cn } from '@/lib/cn'
import { IconButton } from './Button'

export const Dialog = DialogPrimitive.Root
export const DialogTrigger = DialogPrimitive.Trigger
export const DialogClose = DialogPrimitive.Close

interface DialogContentProps extends ComponentProps<typeof DialogPrimitive.Content> {
  /** Renders into this element instead of the document body. */
  container?: HTMLElement | null
}

export function DialogContent({ className, container, children, ...props }: DialogContentProps) {
  return (
    <DialogPrimitive.Portal container={container}>
      <DialogPrimitive.Overlay className="fixed inset-0 z-50 bg-overlay" />
      <DialogPrimitive.Content
        className={cn(
          'fixed top-1/2 left-1/2 z-50 w-110 max-w-[calc(100vw-2rem)] -translate-x-1/2 -translate-y-1/2',
          'rounded-lg border border-border-strong bg-raised text-fg shadow-dialog',
          className,
        )}
        {...props}
      >
        {children}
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
      <DialogPrimitive.Title className="font-display text-xl leading-snug font-semibold tracking-heading">
        {title}
      </DialogPrimitive.Title>
      {closable ? (
        <DialogPrimitive.Close asChild>
          <IconButton
            label={t('ui.close')}
            tooltip={false}
            icon={<X aria-hidden />}
            className="-mt-1 -mr-2 ml-auto"
          />
        </DialogPrimitive.Close>
      ) : null}
    </div>
  )
}

export function DialogBody({ className, ...props }: ComponentProps<'div'>) {
  return <div className={cn('space-y-3 px-5 pt-2 pb-5 text-fg-muted', className)} {...props} />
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
        'flex flex-wrap justify-end gap-2 rounded-b-[calc(var(--radius-lg)-1px)] border-t border-border bg-subtle px-5 py-3',
        className,
      )}
      {...props}
    />
  )
}
