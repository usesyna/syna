import { Check, Minus } from 'lucide-react'
import { Checkbox as CheckboxPrimitive, Switch as SwitchPrimitive } from 'radix-ui'
import type { ComponentProps, ReactNode } from 'react'
import { cn } from '@/lib/cn'

const labelClasses =
  'group/control inline-flex cursor-pointer items-center gap-2 text-md has-disabled:cursor-not-allowed has-disabled:text-fg-disabled'

interface CheckboxProps extends ComponentProps<typeof CheckboxPrimitive.Root> {
  label?: ReactNode
}

export function Checkbox({ label, className, ...props }: CheckboxProps) {
  const box = (
    <CheckboxPrimitive.Root
      className={cn(
        'group/box grid size-4 shrink-0 cursor-pointer place-items-center rounded-xs border-[1.5px] border-border-control bg-raised text-on-secondary',
        'transition-[background-color,border-color] duration-(--duration-fast) ease-out',
        'focus-visible:shadow-focus focus-visible:outline-none',
        'enabled:data-[state=unchecked]:hover:border-fg-subtle enabled:data-[state=unchecked]:group-hover/control:border-fg-subtle',
        'data-[state=checked]:border-secondary data-[state=checked]:bg-secondary',
        'data-[state=indeterminate]:border-secondary data-[state=indeterminate]:bg-secondary',
        'disabled:cursor-not-allowed disabled:border-border disabled:bg-muted',
        'disabled:data-[state=checked]:border-transparent disabled:data-[state=checked]:bg-fg-disabled disabled:data-[state=checked]:text-surface',
        label ? undefined : className,
      )}
      {...props}
    >
      <CheckboxPrimitive.Indicator className="grid place-items-center">
        <Check
          aria-hidden
          className="size-3 stroke-[2.4] group-data-[state=indeterminate]/box:hidden"
        />
        <Minus
          aria-hidden
          className="hidden size-3 stroke-[2.4] group-data-[state=indeterminate]/box:block"
        />
      </CheckboxPrimitive.Indicator>
    </CheckboxPrimitive.Root>
  )
  if (!label) return box
  return (
    <label className={cn(labelClasses, className)}>
      {box}
      {label}
    </label>
  )
}

interface SwitchProps extends ComponentProps<typeof SwitchPrimitive.Root> {
  label?: ReactNode
}

export function Switch({ label, className, ...props }: SwitchProps) {
  const control = (
    <SwitchPrimitive.Root
      className={cn(
        'group/switch relative h-4.5 w-7.5 shrink-0 cursor-pointer rounded-full bg-border-control shadow-[inset_0_1px_1px_var(--glass-border)]',
        'transition-colors duration-(--duration-base) ease-out',
        'focus-visible:shadow-focus focus-visible:outline-none',
        'data-[state=checked]:bg-secondary disabled:cursor-not-allowed disabled:bg-muted',
        label ? undefined : className,
      )}
      {...props}
    >
      <SwitchPrimitive.Thumb
        className={cn(
          'block size-3.5 translate-x-0.5 rounded-full bg-on-secondary shadow-control',
          'transition-[translate] duration-(--duration-base) ease-spring',
          'data-[state=checked]:translate-x-3.5',
          'group-disabled/switch:bg-fg-disabled group-disabled/switch:shadow-none',
        )}
      />
    </SwitchPrimitive.Root>
  )
  if (!label) return control
  return (
    <label className={cn(labelClasses, className)}>
      {control}
      {label}
    </label>
  )
}
