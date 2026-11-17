import { Tabs as TabsPrimitive } from 'radix-ui'
import type { ComponentProps } from 'react'
import { cn } from '@/lib/cn'

export const Tabs = TabsPrimitive.Root

export function TabsList({ className, ...props }: ComponentProps<typeof TabsPrimitive.List>) {
  return (
    <TabsPrimitive.List className={cn('flex gap-5 border-b border-border', className)} {...props} />
  )
}

export function TabsTrigger({ className, ...props }: ComponentProps<typeof TabsPrimitive.Trigger>) {
  return (
    <TabsPrimitive.Trigger
      className={cn(
        'relative inline-flex h-9 shrink-0 cursor-pointer items-center gap-1.5 text-sm font-medium whitespace-nowrap text-fg-muted',
        'transition-colors duration-(--duration-fast) ease-out hover:not-disabled:text-fg',
        'data-[state=active]:font-semibold data-[state=active]:text-fg',
        'data-[state=active]:after:absolute data-[state=active]:after:inset-x-0 data-[state=active]:after:-bottom-px data-[state=active]:after:h-0.5 data-[state=active]:after:rounded-t-xs data-[state=active]:after:bg-secondary-text',
        // The ring sits around the label, inside the bar, so the underline stays clean.
        'focus-visible:outline-none focus-visible:before:absolute focus-visible:before:inset-x-[-7px] focus-visible:before:inset-y-1.25 focus-visible:before:rounded-sm focus-visible:before:outline-2 focus-visible:before:outline-focus',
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
