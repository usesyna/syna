import { Tabs as TabsPrimitive } from 'radix-ui'
import type { ComponentProps } from 'react'
import { cn } from '@/lib/cn'

export const Tabs = TabsPrimitive.Root

export function TabsList({ className, ...props }: ComponentProps<typeof TabsPrimitive.List>) {
  return (
    <TabsPrimitive.List className={cn('flex gap-5 border-b border-border', className)} {...props} />
  )
}

const tabBase = cn(
  'relative inline-flex h-9 pointer-coarse:h-11 pointer-coarse:min-w-11 pointer-coarse:justify-center shrink-0 cursor-pointer items-center gap-1.5 text-sm font-medium whitespace-nowrap text-fg-muted',
  'transition-colors duration-(--duration-fast) ease-out hover:text-fg',
  // The ring sits around the label, inside the bar, so the underline stays clean.
  'focus-visible:outline-none focus-visible:before:absolute focus-visible:before:inset-x-[-7px] focus-visible:before:inset-y-1.25 focus-visible:before:rounded-sm focus-visible:before:outline-2 focus-visible:before:outline-focus',
)

/**
 * A tab that is a link, for section navigation (settings, account, admin):
 * the current one, marked aria-current="page", is underlined in pine.
 */
export const navTabClasses = cn(
  tabBase,
  'aria-[current=page]:font-semibold aria-[current=page]:text-fg',
  'aria-[current=page]:after:absolute aria-[current=page]:after:inset-x-0 aria-[current=page]:after:-bottom-px aria-[current=page]:after:h-0.5 aria-[current=page]:after:rounded-t-xs aria-[current=page]:after:bg-secondary-text',
)

/** A tab that is a toggle, for narrowing a list in place: the pressed one is underlined. */
export const toggleTabClasses = cn(
  tabBase,
  'aria-pressed:font-semibold aria-pressed:text-fg',
  'aria-pressed:after:absolute aria-pressed:after:inset-x-0 aria-pressed:after:-bottom-px aria-pressed:after:h-0.5 aria-pressed:after:rounded-t-xs aria-pressed:after:bg-secondary-text',
)

export function TabsTrigger({ className, ...props }: ComponentProps<typeof TabsPrimitive.Trigger>) {
  return (
    <TabsPrimitive.Trigger
      className={cn(
        tabBase,
        'data-[state=active]:font-semibold data-[state=active]:text-fg',
        'data-[state=active]:after:absolute data-[state=active]:after:inset-x-0 data-[state=active]:after:-bottom-px data-[state=active]:after:h-0.5 data-[state=active]:after:rounded-t-xs data-[state=active]:after:bg-secondary-text',
        'disabled:cursor-not-allowed disabled:text-fg-disabled',
        className,
      )}
      {...props}
    />
  )
}

export function TabsContent({ className, ...props }: ComponentProps<typeof TabsPrimitive.Content>) {
  return <TabsPrimitive.Content className={cn('pt-4', className)} {...props} />
}
