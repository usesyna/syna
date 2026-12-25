import { ChevronRight } from 'lucide-react'
import { useState } from 'react'
import type { ReactNode } from 'react'
import { cn } from '@/lib/cn'

/** The rare fields of a dialog, closed, with what they hold beside the name. */
export function Fold({
  label,
  hint,
  children,
}: {
  label: string
  hint?: string
  children: ReactNode
}) {
  const [open, setOpen] = useState(false)
  return (
    <div className="grid gap-2">
      <button
        type="button"
        aria-expanded={open}
        onClick={() => setOpen(!open)}
        className="flex min-h-8 cursor-pointer flex-wrap items-center gap-x-2 justify-self-start rounded-sm text-left outline-none focus-visible:shadow-focus max-[760px]:min-h-11"
      >
        <ChevronRight
          aria-hidden
          className={cn(
            '-ml-0.5 size-4 text-fg-subtle transition-[rotate] duration-(--duration-fast)',
            open && 'rotate-90',
          )}
        />
        <span className="font-semibold text-fg">{label}</span>
        {hint && !open ? <span className="text-sm text-fg-subtle">{hint}</span> : null}
      </button>
      {open ? <div className="grid gap-4 pb-1">{children}</div> : null}
    </div>
  )
}
