import { Dialog as DialogPrimitive } from 'radix-ui'
import type { ComponentProps, ReactNode } from 'react'
import { cn } from '@/lib/cn'
import { veilClasses } from './Dialog'
import { menuItemClasses } from './DropdownMenu'
import { ModalLayer } from './layer'

interface PhoneSheetProps extends Omit<ComponentProps<typeof DialogPrimitive.Content>, 'title'> {
  open: boolean
  onOpenChange: (open: boolean) => void
  /** Accessible name of the sheet. */
  title: string
}

/** What a menu becomes on a phone: a sheet that rises from the bottom, with rows a finger can hit. */
export function PhoneSheet({
  open,
  onOpenChange,
  title,
  className,
  children,
  ...props
}: PhoneSheetProps) {
  return (
    <DialogPrimitive.Root open={open} onOpenChange={onOpenChange}>
      <DialogPrimitive.Portal>
        <DialogPrimitive.Overlay className={veilClasses} />
        <DialogPrimitive.Content
          aria-describedby={undefined}
          className={cn(
            'glass-modal fixed right-(--sheet-right) bottom-(--sheet-bottom) left-(--sheet-left) z-(--z-modal) mx-auto flex max-w-160 max-h-[calc(var(--screen)-4.5rem)] flex-col overflow-y-auto rounded-xl p-1.5 pt-4 text-sm text-fg outline-none',
            'before:absolute before:top-1.5 before:left-1/2 before:h-1 before:w-9 before:-translate-x-1/2 before:rounded-full before:bg-border-control',
            'data-[state=open]:anim-sheet-up data-[state=closed]:anim-sheet-up-out',
            className,
          )}
          {...props}
        >
          <DialogPrimitive.Title className="sr-only">{title}</DialogPrimitive.Title>
          <ModalLayer>{children}</ModalLayer>
        </DialogPrimitive.Content>
      </DialogPrimitive.Portal>
    </DialogPrimitive.Root>
  )
}

interface PhoneSheetItemProps {
  icon?: ReactNode
  /** Trailing detail, such as the current value. */
  end?: ReactNode
  onClick: () => void
  children: ReactNode
  expanded?: boolean
  /** Destructive items go last, below a separator. */
  danger?: boolean
}

export function PhoneSheetItem({
  icon,
  end,
  onClick,
  children,
  expanded,
  danger,
}: PhoneSheetItemProps) {
  return (
    <button
      type="button"
      onClick={onClick}
      aria-expanded={expanded}
      className={cn(
        menuItemClasses,
        'min-h-11 hover:bg-glass-hover focus-visible:bg-glass-accent',
        danger && 'text-danger-text [&>svg]:text-danger-text',
      )}
    >
      {icon}
      <span className="min-w-0 flex-1 truncate">{children}</span>
      {end ? <span className="truncate text-fg-subtle">{end}</span> : null}
    </button>
  )
}
