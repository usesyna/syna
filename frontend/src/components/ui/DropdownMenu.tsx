import { Check } from 'lucide-react'
import { DropdownMenu as MenuPrimitive } from 'radix-ui'
import type { ComponentProps, ReactNode } from 'react'
import { cn } from '@/lib/cn'
import { Kbd } from './Kbd'

export const DropdownMenu = MenuPrimitive.Root
export const DropdownMenuTrigger = MenuPrimitive.Trigger
export const DropdownMenuGroup = MenuPrimitive.Group
export const DropdownMenuRadioGroup = MenuPrimitive.RadioGroup

export const menuSurfaceClasses =
  'z-50 min-w-54 rounded-md border border-border-strong bg-raised p-1 text-sm text-fg shadow-pop'

interface DropdownMenuContentProps extends ComponentProps<typeof MenuPrimitive.Content> {
  container?: HTMLElement | null
}

export function DropdownMenuContent({
  className,
  sideOffset = 4,
  container,
  ...props
}: DropdownMenuContentProps) {
  return (
    <MenuPrimitive.Portal container={container}>
      <MenuPrimitive.Content
        sideOffset={sideOffset}
        collisionPadding={8}
        className={cn(menuSurfaceClasses, className)}
        {...props}
      />
    </MenuPrimitive.Portal>
  )
}

export const menuItemClasses = cn(
  'flex h-(--row-height) w-full cursor-pointer items-center gap-2 rounded-xs px-2 text-left font-medium outline-none select-none',
  '[&>svg]:text-fg-subtle data-highlighted:bg-muted',
  'data-disabled:cursor-not-allowed data-disabled:bg-transparent data-disabled:text-fg-disabled data-disabled:[&>svg]:text-current',
)

interface DropdownMenuItemProps extends ComponentProps<typeof MenuPrimitive.Item> {
  icon?: ReactNode
  shortcut?: string
  /** Trailing detail, such as the current value. */
  end?: ReactNode
  /** Destructive items go last, below a separator. */
  danger?: boolean
}

export function DropdownMenuItem({
  icon,
  shortcut,
  end,
  danger,
  className,
  children,
  ...props
}: DropdownMenuItemProps) {
  return (
    <MenuPrimitive.Item
      className={cn(
        menuItemClasses,
        danger && 'text-danger-text data-highlighted:bg-danger-soft [&>svg]:text-danger-text',
        className,
      )}
      {...props}
    >
      {icon}
      <span className="min-w-0 flex-1 truncate">{children}</span>
      {end ? <span className="text-fg-subtle">{end}</span> : null}
      {shortcut ? <Kbd>{shortcut}</Kbd> : null}
    </MenuPrimitive.Item>
  )
}

interface DropdownMenuRadioItemProps extends ComponentProps<typeof MenuPrimitive.RadioItem> {
  icon?: ReactNode
}

export function DropdownMenuRadioItem({
  icon,
  className,
  children,
  ...props
}: DropdownMenuRadioItemProps) {
  return (
    <MenuPrimitive.RadioItem className={cn(menuItemClasses, className)} {...props}>
      {icon}
      <span className="min-w-0 flex-1 truncate">{children}</span>
      <MenuPrimitive.ItemIndicator className="grid place-items-center text-fg-subtle">
        <Check aria-hidden />
      </MenuPrimitive.ItemIndicator>
    </MenuPrimitive.RadioItem>
  )
}

export const menuLabelClasses = 'px-2 pt-1.5 pb-1 text-xs font-semibold text-fg-subtle'
export const menuSeparatorClasses = '-mx-1 my-1 h-px bg-border'

export function DropdownMenuLabel({
  className,
  ...props
}: ComponentProps<typeof MenuPrimitive.Label>) {
  return <MenuPrimitive.Label className={cn(menuLabelClasses, className)} {...props} />
}

export function DropdownMenuSeparator({
  className,
  ...props
}: ComponentProps<typeof MenuPrimitive.Separator>) {
  return <MenuPrimitive.Separator className={cn(menuSeparatorClasses, className)} {...props} />
}
