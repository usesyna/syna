import { TriangleAlert } from 'lucide-react'
import type { ReactNode } from 'react'
import { cn } from '@/lib/cn'

/** An error about the whole form, announced as soon as it appears. */
export function FormAlert({ children, className }: { children: ReactNode; className?: string }) {
  return (
    <div
      role="alert"
      className={cn(
        'flex items-start gap-2.5 rounded-md bg-danger-soft py-2.5 pr-3 pl-3 text-sm leading-snug text-danger-text',
        className,
      )}
    >
      <TriangleAlert aria-hidden className="mt-px" />
      <div className="min-w-0 wrap-anywhere">{children}</div>
    </div>
  )
}
