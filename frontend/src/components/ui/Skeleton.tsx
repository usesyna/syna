import type { ComponentProps } from 'react'
import { cn } from '@/lib/cn'

/** A placeholder bar while content loads. Set the width to the expected text length. */
export function Skeleton({ className, ...props }: ComponentProps<'span'>) {
  return (
    <span
      aria-hidden
      className={cn('block h-2.5 rounded-xs bg-muted motion-safe:animate-pulse', className)}
      {...props}
    />
  )
}
