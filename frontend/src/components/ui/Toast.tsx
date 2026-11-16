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
        'fixed right-4 bottom-4 z-[100] flex w-90 max-w-[calc(100vw-2rem)] flex-col gap-2 outline-none',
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
        'flex w-full items-center gap-2.5 rounded-md border border-border-strong bg-raised py-2.5 pr-2 pl-3 text-sm shadow-pop',
        className,
      )}
      {...props}
    >
      <Icon aria-hidden className={tone === 'error' ? 'text-danger-text' : 'text-success'} />
      <div className="min-w-0 flex-1">
        <ToastPrimitive.Title className="font-medium">{title}</ToastPrimitive.Title>
        {description ? (
          <ToastPrimitive.Description className="text-xs text-fg-subtle">
            {description}
          </ToastPrimitive.Description>
        ) : null}
      </div>
      {action ? (
        <ToastPrimitive.Action asChild altText={action.altText ?? action.label}>
          <button
            type="button"
            onClick={action.onClick}
            className="cursor-pointer px-1 font-semibold text-secondary-text underline-offset-2 hover:underline"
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
