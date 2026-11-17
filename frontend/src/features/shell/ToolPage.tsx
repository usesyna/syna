import type { ReactNode } from 'react'
import { cn } from '@/lib/cn'

interface ToolPageProps {
  /**
   * `fixed`: the page is exactly the visible sheet under the top bar and never
   * scrolls it, for tools that pan their own surface (a whiteboard).
   * `scroll`: the page is at least that tall and scrolls in the sheet like any
   * other, so a child can stay pinned with `sticky bottom-0` while content
   * passes under it (the Ask composer).
   */
  mode?: 'fixed' | 'scroll'
  children: ReactNode
  className?: string
}

/**
 * A page that works as a tool filling the sheet, instead of a document that
 * grows with its content. It stays inside the shell's scrolling <main>, so the
 * top bar, its slots and its hairline behave as on every other page; it only
 * takes the height of the sheet below the top bar.
 */
export function ToolPage({ mode = 'fixed', children, className }: ToolPageProps) {
  return (
    <div
      data-tool-page={mode}
      className={cn(
        'flex flex-col',
        mode === 'fixed' ? 'h-full min-h-0 overflow-hidden' : 'min-h-full',
        className,
      )}
    >
      {children}
    </div>
  )
}
