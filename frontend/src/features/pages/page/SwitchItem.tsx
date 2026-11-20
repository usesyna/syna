import { DropdownMenu as MenuPrimitive } from 'radix-ui'
import type { ReactNode } from 'react'
import { menuItemClasses } from '@/components/ui/DropdownMenu'
import { cn } from '@/lib/cn'

interface SwitchItemProps {
  icon: ReactNode
  label: string
  checked: boolean
  onCheckedChange: (checked: boolean) => void
  /** Said under the row when the server refused the change. */
  failed?: boolean
  failedMessage: string
}

/**
 * A switch of the page menu. It is a menu item, so the keyboard and screen readers treat it
 * as one; the menu stays open, as the page moves.
 */
export function SwitchItem({
  icon,
  label,
  checked,
  onCheckedChange,
  failed,
  failedMessage,
}: SwitchItemProps) {
  return (
    <>
      <MenuPrimitive.CheckboxItem
        checked={checked}
        onCheckedChange={onCheckedChange}
        onSelect={(event) => event.preventDefault()}
        className={cn(menuItemClasses, 'group/switch')}
      >
        {icon}
        <span className="min-w-0 flex-1 truncate">{label}</span>
        <span
          aria-hidden
          className={cn(
            'relative h-4.5 w-7.5 shrink-0 rounded-full bg-border-control shadow-[inset_0_1px_1px_var(--glass-border)]',
            'transition-colors duration-(--duration-base) ease-out group-data-[state=checked]/switch:bg-secondary',
          )}
        >
          <span
            className={cn(
              'absolute top-0.5 left-0.5 size-3.5 rounded-full bg-on-secondary shadow-control',
              'transition-[translate] duration-(--duration-base) ease-spring group-data-[state=checked]/switch:translate-x-3',
            )}
          />
        </span>
      </MenuPrimitive.CheckboxItem>
      {failed ? (
        <p role="status" className="px-2 pt-0.5 pb-1.5 text-xs leading-snug text-fg-subtle">
          {failedMessage}
        </p>
      ) : null}
    </>
  )
}
