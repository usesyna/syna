import type { ComponentProps } from 'react'
import { cn } from '@/lib/cn'

/** Classes for a placeholder shape: a muted fill with a slow shimmer, still under reduced motion. */
export const skeletonClasses = cn(
  'relative block overflow-hidden rounded-xs bg-muted',
  'motion-safe:after:absolute motion-safe:after:inset-0 motion-safe:after:bg-linear-to-r motion-safe:after:from-transparent motion-safe:after:via-raised/70 motion-safe:after:to-transparent',
  'motion-safe:after:animate-[syna-shimmer_1.6s_var(--ease-out)_infinite]',
)

/** A placeholder bar while content loads. Set the width to the expected text length. */
export function Skeleton({ className, ...props }: ComponentProps<'span'>) {
  return <span aria-hidden className={cn(skeletonClasses, 'h-2.5', className)} {...props} />
}
