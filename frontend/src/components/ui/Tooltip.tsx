import { Tooltip as TooltipPrimitive } from 'radix-ui'
import type { FocusEvent, ReactNode } from 'react'
import { cn } from '@/lib/cn'
import { Kbd } from './Kbd'

export const TooltipProvider = TooltipPrimitive.Provider

interface TooltipProps {
  content: ReactNode
  shortcut?: string
  children: ReactNode
  side?: 'top' | 'right' | 'bottom' | 'left'
  align?: 'start' | 'center' | 'end'
  open?: boolean
  defaultOpen?: boolean
  onOpenChange?: (open: boolean) => void
  className?: string
}

/**
 * A tooltip opens on focus only when the focus shows (keyboard). Focus moved by
 * code, such as a panel or a sheet opening on its close button, or after a tap,
 * leaves it closed. Preventing the default skips Radix's own focus handler.
 */
function keyboardFocusOnly(event: FocusEvent<HTMLElement>) {
  if (!event.currentTarget.matches(':focus-visible')) event.preventDefault()
}

export function Tooltip({
  content,
  shortcut,
  children,
  side = 'top',
  align = 'center',
  open,
  defaultOpen,
  onOpenChange,
  className,
}: TooltipProps) {
  return (
    <TooltipPrimitive.Root open={open} defaultOpen={defaultOpen} onOpenChange={onOpenChange}>
      <TooltipPrimitive.Trigger asChild onFocus={keyboardFocusOnly}>
        {children}
      </TooltipPrimitive.Trigger>
      <TooltipPrimitive.Portal>
        <TooltipPrimitive.Content
          side={side}
          align={align}
          sideOffset={6}
          collisionPadding={8}
          className={cn(
            'z-(--z-toast) inline-flex max-w-60 items-center gap-2 rounded-sm bg-inverse px-2 py-1.25 shadow-tooltip',
            'text-xs leading-snug font-medium text-fg-inverse',
            'origin-(--radix-tooltip-content-transform-origin) data-[state=closed]:anim-exit data-[state=delayed-open]:anim-pop data-[state=instant-open]:anim-pop',
            className,
          )}
        >
          {content}
          {shortcut ? <Kbd tone="inverse">{shortcut}</Kbd> : null}
        </TooltipPrimitive.Content>
      </TooltipPrimitive.Portal>
    </TooltipPrimitive.Root>
  )
}
