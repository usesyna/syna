import type { ReactNode } from 'react'
import { useContext, useId } from 'react'
import { LineBodyContext } from '@/features/settings/lines/context'

interface SectionProps {
  title: ReactNode
  lead?: ReactNode
  children: ReactNode
}

/** One topic of the account: its name and what it is for on the left, its controls on the right. */
export function AccountSection({ title, lead, children }: SectionProps) {
  const id = useId()
  // Inside an open line of Settings, the line already names it.
  if (useContext(LineBodyContext)) return <div className="min-w-0">{children}</div>
  return (
    <section
      aria-labelledby={id}
      className="grid gap-4 border-t border-border py-8 first:border-t-0 first:pt-0 sm:grid-cols-[13rem_minmax(0,1fr)] sm:gap-10"
    >
      <div>
        <h2 id={id} className="font-display text-xl font-semibold tracking-heading">
          {title}
        </h2>
        {lead ? <p className="mt-1 text-sm text-fg-subtle">{lead}</p> : null}
      </div>
      <div className="min-w-0">{children}</div>
    </section>
  )
}
