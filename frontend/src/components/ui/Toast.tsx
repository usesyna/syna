import { TriangleAlert, CircleCheck, X } from 'lucide-react'
import { Toast as ToastPrimitive } from 'radix-ui'
import type { ComponentProps, ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { cn } from '@/lib/cn'
import { IconButton } from './Button'
import { iconSm } from './icon'

export function ToastProvider(props: ComponentProps<typeof ToastPrimitive.Provider>) {
  const { t } = useTranslation()
  return <ToastPrimitive.Provider label={t('ui.notification')} {...props} />
}

export function ToastViewport({
  className,
  ...props
}: ComponentProps<typeof ToastPrimitive.Viewport>) {
  return (
    <ToastPrimitive.Viewport
      className={cn(
        'fixed right-4 bottom-[calc(var(--space-4)+var(--bottom-inset))] z-(--z-toast) flex w-90 max-w-[calc(100vw-2rem)] flex-col gap-2 outline-none',
        className,
      )}
      {...props}
    />
  )
}

interface ToastProps extends Omit<ComponentProps<typeof ToastPrimitive.Root>, 'title'> {
  tone?: 'success' | 'error'
  title: ReactNode
  description?: ReactNode
  /** A way back or forward, such as Undo or Reconnect. */
  action?: { label: string; altText?: string; onClick: () => void }
}

/** Confirms something that already happened. Errors that need a decision stay inline. */
export function Toast({
  tone = 'success',
  title,
  description,
  action,
  className,
  ...props
}: ToastProps) {
  const { t } = useTranslation()
  const Icon = tone === 'error' ? TriangleAlert : CircleCheck
  return (
    <ToastPrimitive.Root
      type={tone === 'error' ? 'foreground' : 'background'}
      className={cn(
        'glass flex min-h-11 w-full items-center gap-2 rounded-lg py-1.5 pr-1.5 pl-3 text-sm font-medium',
        'origin-bottom-right data-[state=open]:anim-pop data-[state=closed]:anim-exit',
        'data-[swipe=move]:translate-x-(--radix-toast-swipe-move-x) data-[swipe=end]:anim-fade-out',
        className,
      )}
      {...props}
    >
      <Icon aria-hidden className={tone === 'error' ? 'text-danger-text' : 'text-success-text'} />
      <div className="min-w-0 flex-1">
        <ToastPrimitive.Title className="font-medium">{title}</ToastPrimitive.Title>
        {description ? (
          <ToastPrimitive.Description className="text-xs font-regular text-fg-muted">
            {description}
          </ToastPrimitive.Description>
        ) : null}
      </div>
      {action ? (
        <ToastPrimitive.Action asChild altText={action.altText ?? action.label}>
          <button
            type="button"
            onClick={action.onClick}
            className="h-(--control-sm) cursor-pointer rounded-md px-2 font-semibold text-secondary-text transition-colors duration-(--duration-fast) ease-out hover:bg-glass-hover"
          >
            {action.label}
          </button>
        </ToastPrimitive.Action>
      ) : null}
      <ToastPrimitive.Close asChild>
        <IconButton
          label={t('ui.dismiss')}
          tooltip={false}
          size="xs"
          icon={<X aria-hidden className={iconSm} />}
        />
      </ToastPrimitive.Close>
    </ToastPrimitive.Root>
  )
}
