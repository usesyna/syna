import { Check } from 'lucide-react'
import type { ReactNode } from 'react'
import { iconSm } from '@/components/ui/icon'
import { cn } from '@/lib/cn'

interface StepProps {
  number: number
  title: string
  lead?: ReactNode
  /** Ticked once the person has done what the step asks. */
  done?: boolean
  /** Shows the heading only, until the step before it is finished. */
  locked?: boolean
  children?: ReactNode
}

/** One calm step of a guided flow: a number on a rail, a heading, a sentence and the work. */
export function Step({ number, title, lead, done = false, locked = false, children }: StepProps) {
  const id = `step-${number}`
  return (
    <section
      aria-labelledby={id}
      className={cn(
        'relative grid grid-cols-[1.75rem_minmax(0,1fr)] gap-x-4 pb-10 last:pb-0',
        // The rail that joins the numbers.
        'before:absolute before:top-9 before:bottom-2 before:left-3.25 before:w-px before:bg-border last:before:hidden',
      )}
    >
      <span
        aria-hidden
        className={cn(
          'mt-0.5 grid size-7 place-items-center rounded-full text-xs font-bold tabular-nums',
          done
            ? 'bg-success-soft text-success-text'
            : locked
              ? 'border-[1.5px] border-border-control text-fg-disabled'
              : 'bg-secondary text-on-secondary',
        )}
      >
        {done ? <Check className={iconSm} /> : number}
      </span>
      <div className="min-w-0">
        <h2
          id={id}
          className={cn(
            'font-display text-xl font-semibold tracking-heading',
            locked && 'text-fg-subtle',
          )}
        >
          {title}
        </h2>
        {lead && !locked ? <p className="mt-1 max-w-(--measure) text-fg-muted">{lead}</p> : null}
        {locked ? null : <div className="mt-5">{children}</div>}
      </div>
    </section>
  )
}
