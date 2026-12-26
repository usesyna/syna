import { Popover as PopoverPrimitive } from 'radix-ui'
import type { ComponentProps } from 'react'
import { cn } from '@/lib/cn'
import { useInModalLayer } from './layer'

export const Popover = PopoverPrimitive.Root
export const PopoverTrigger = PopoverPrimitive.Trigger
export const PopoverAnchor = PopoverPrimitive.Anchor
export const PopoverClose = PopoverPrimitive.Close
export const PopoverArrow = PopoverPrimitive.Arrow

/** A floating popover: float glass, radius 12, growing from the corner it hangs from. */
export const popoverSurfaceClasses = cn(
  'glass z-(--z-float) rounded-lg text-sm text-fg outline-none',
  'origin-(--radix-popover-content-transform-origin) data-[state=open]:anim-pop data-[state=closed]:anim-exit',
)

export function PopoverContent({
  className,
  sideOffset = 6,
  align = 'start',
  ...props
}: ComponentProps<typeof PopoverPrimitive.Content>) {
  // Opened from a dialog or the row view, it floats above that layer instead of behind it.
  const inModal = useInModalLayer()
  return (
    <PopoverPrimitive.Portal>
      <PopoverPrimitive.Content
        sideOffset={sideOffset}
        align={align}
        collisionPadding={8}
        className={cn(
          popoverSurfaceClasses,
          'w-72 max-w-[calc(100vw-1rem)] p-3',
          'max-[760px]:max-h-(--radix-popover-content-available-height) max-[760px]:overflow-y-auto',
          inModal && 'z-(--z-menu)',
          className,
        )}
        {...props}
      />
    </PopoverPrimitive.Portal>
  )
}
