import { ChevronDown } from 'lucide-react'
import { useId, useState } from 'react'
import type { ReactNode } from 'react'
import { cn } from '@/lib/cn'

/** Something rare inside a dialog: its name, how it is now, and the rest once opened. */
export function Fold({
  title,
  value,
  children,
}: {
  title: string
  value?: ReactNode
  children: ReactNode
}) {
  const [open, setOpen] = useState(false)
  const id = useId()
  return (
    <div className="border-t border-glass-divider last-of-type:border-b">
      <button
        type="button"
        aria-expanded={open}
        aria-controls={open ? id : undefined}
        onClick={() => setOpen(!open)}
        className="flex min-h-11 w-full cursor-pointer items-center gap-3 rounded-sm text-left outline-none focus-visible:shadow-focus"
      >
        <span className="min-w-0 flex-1 text-sm font-semibold">{title}</span>
        <span className="min-w-0 truncate text-sm text-fg-muted">{value}</span>
        <ChevronDown
          aria-hidden
          className={cn(
            'size-4 shrink-0 text-fg-subtle transition-[rotate] duration-(--duration-base) ease-spring',
            open && 'rotate-180',
          )}
        />
      </button>
      {open ? (
        <div id={id} className="grid gap-3 pt-1 pb-4 anim-fade">
          {children}
        </div>
      ) : null}
    </div>
  )
}
