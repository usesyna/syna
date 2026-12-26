import { Check, ChevronRight } from 'lucide-react'
import { DropdownMenu as MenuPrimitive } from 'radix-ui'
import { createContext, useCallback, useContext, useRef } from 'react'
import type { ComponentProps, ReactNode } from 'react'
import { cn } from '@/lib/cn'
import { PHONE, useMediaQuery } from '@/lib/useMediaQuery'
import { Kbd } from './Kbd'
import { useInModalLayer } from './layer'

export const DropdownMenu = MenuPrimitive.Root
export const DropdownMenuTrigger = MenuPrimitive.Trigger
export const DropdownMenuGroup = MenuPrimitive.Group
export const DropdownMenuRadioGroup = MenuPrimitive.RadioGroup
export const DropdownMenuSub = MenuPrimitive.Sub

/** A floating menu: float glass, radius 12, growing from the corner it hangs from. */
export const menuSurfaceClasses = cn(
  'glass z-(--z-float) min-w-56 rounded-lg p-1 text-sm text-fg outline-none',
  // On a phone a long menu scrolls inside what the screen has left.
  'max-w-[calc(100vw-1rem)] max-[760px]:max-h-(--radix-popper-available-height) max-[760px]:overflow-y-auto',
  'origin-(--radix-dropdown-menu-content-transform-origin) data-[state=open]:anim-pop data-[state=closed]:anim-exit',
)

const MenuReturnContext = createContext<((event?: Event) => void) | null>(null)

/**
 * Opens what a menu item asks for, such as a dialog, only once the menu has closed and
 * given the focus back to its button. Opened sooner, the closing menu takes the focus back
 * from the dialog's first field. Closed, the dialog gives the focus back to that button.
 *
 * Put `trigger` on the menu's trigger, `onCloseAutoFocus` on its content and `later(open)`
 * in the item, and render the dialogs inside `<MenuReturnFocus value={returnFocus}>`.
 */
export function useOpenAfterMenu() {
  const pending = useRef<(() => void) | null>(null)
  const trigger = useRef<HTMLButtonElement | null>(null)
  const opener = useRef<HTMLElement | null>(null)
  const setTrigger = useCallback((node: HTMLButtonElement | null) => {
    trigger.current = node
  }, [])
  const later = useCallback((open: () => void) => {
    pending.current = open
  }, [])
  const onCloseAutoFocus = useCallback(() => {
    const open = pending.current
    pending.current = null
    if (!open) return
    opener.current = trigger.current
    open()
  }, [])
  // Called as a dialog or picker closes: a focus left on nothing comes back to the menu's
  // button, and with the close event, instead of going to the picker's own trigger.
  const returnFocus = useCallback((event?: Event) => {
    const target = opener.current
    if (!target || event?.defaultPrevented) return
    // A dialog closing over another one leaves the focus to that one.
    if (document.querySelector('[role="dialog"][data-state="open"]')) return
    opener.current = null
    // A click elsewhere already put the focus where the person wanted it.
    const active = document.activeElement
    if (!target.isConnected || (active && active !== document.body)) return
    event?.preventDefault()
    target.focus()
  }, [])
  return { trigger: setTrigger, later, onCloseAutoFocus, returnFocus }
}

/** Dialogs inside give the focus back to the menu button they were opened from. */
export const MenuReturnFocus = MenuReturnContext.Provider

/** What a closing dialog calls to give the focus back to the menu it was opened from. */
export function useMenuReturnFocus() {
  return useContext(MenuReturnContext)
}

interface DropdownMenuContentProps extends ComponentProps<typeof MenuPrimitive.Content> {
  container?: HTMLElement | null
}

export function DropdownMenuContent({
  className,
  sideOffset = 4,
  container,
  ...props
}: DropdownMenuContentProps) {
  // Opened from a dialog or the phone drawer, the menu goes above that layer.
  const inModal = useInModalLayer()
  return (
    <MenuPrimitive.Portal container={container}>
      <MenuPrimitive.Content
        sideOffset={sideOffset}
        collisionPadding={8}
        className={cn(menuSurfaceClasses, inModal && 'z-(--z-menu)', className)}
        {...props}
      />
    </MenuPrimitive.Portal>
  )
}

/** A row inside a floating layer: radius 8, keyboard and pointer selection in pine tint. */
export const menuItemClasses = cn(
  'flex min-h-(--row-height) w-full cursor-pointer items-center gap-2 rounded-md px-2 text-left font-medium outline-none select-none',
  'transition-colors duration-(--duration-fast) ease-out',
  '[&>svg]:text-fg-subtle data-highlighted:bg-glass-accent data-highlighted:[&>svg]:text-secondary-text',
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
        danger &&
          'text-danger-text data-highlighted:bg-danger-soft [&>svg]:text-danger-text data-highlighted:[&>svg]:text-danger-text',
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
export const menuSeparatorClasses = 'mx-2 my-1 h-px bg-glass-divider'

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

interface DropdownMenuSubTriggerProps extends ComponentProps<typeof MenuPrimitive.SubTrigger> {
  icon?: ReactNode
  /** Trailing detail, such as the current value. */
  end?: ReactNode
}

/** An item that opens a submenu: to the side on a pointer, with → or Enter from the keyboard. */
export function DropdownMenuSubTrigger({
  icon,
  end,
  className,
  children,
  ...props
}: DropdownMenuSubTriggerProps) {
  return (
    <MenuPrimitive.SubTrigger
      className={cn(menuItemClasses, 'data-[state=open]:bg-glass-accent', className)}
      {...props}
    >
      {icon}
      <span className="min-w-0 flex-1 truncate">{children}</span>
      {end ? <span className="truncate text-fg-subtle">{end}</span> : null}
      <ChevronRight aria-hidden className="size-3.5" />
    </MenuPrimitive.SubTrigger>
  )
}

/** A phone has no room beside a menu: there a submenu opens over the menu it comes from. */
export function useSubMenuOffset(beside = 6) {
  return useMediaQuery(PHONE) ? -200 : beside
}

export function DropdownMenuSubContent({
  className,
  sideOffset = 6,
  ...props
}: ComponentProps<typeof MenuPrimitive.SubContent>) {
  const inModal = useInModalLayer()
  const offset = useSubMenuOffset(sideOffset)
  return (
    <MenuPrimitive.Portal>
      <MenuPrimitive.SubContent
        sideOffset={offset}
        collisionPadding={8}
        className={cn(
          menuSurfaceClasses,
          'origin-(--radix-dropdown-menu-content-transform-origin)',
          inModal && 'z-(--z-menu)',
          className,
        )}
        {...props}
      />
    </MenuPrimitive.Portal>
  )
}
