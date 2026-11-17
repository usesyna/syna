import { Presentation } from 'lucide-react'
import { cn } from '@/lib/cn'

/** The icon of a whiteboard, the same in the tree, the lists, the trash and the palette. */
export function BoardIcon({ className }: { className?: string }) {
  return <Presentation aria-hidden className={cn('shrink-0', className)} />
}
