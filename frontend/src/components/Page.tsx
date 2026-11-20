import type { ReactNode } from 'react'
import { cn } from '@/lib/cn'

interface PageProps {
  title: ReactNode
  /** One or two sentences under the title: what this page is for. */
  lead?: ReactNode
  /** Buttons on the right of the title. */
  actions?: ReactNode
  /** Small line above the title, such as the kind of page. */
  eyebrow?: ReactNode
  /** Under the lead, across the header: who the page applies to, for example. */
  below?: ReactNode
  children?: ReactNode
  className?: string
}

/** The frame of an app page inside the shell: title, lead and content. */
export function Page({ title, lead, actions, eyebrow, below, children, className }: PageProps) {
  return (
    <div className={cn('mx-auto w-full max-w-200 px-5 pt-6 pb-16 sm:px-10 sm:pt-8', className)}>
      <header className="flex flex-wrap items-start gap-x-6 gap-y-4">
        <div className="min-w-0 flex-1 basis-80">
          {eyebrow ? (
            <div className="mb-2 flex flex-wrap items-center gap-2 text-sm text-fg-subtle">
              {eyebrow}
            </div>
          ) : null}
          <h1 className="font-display text-3xl leading-tight font-bold tracking-display text-balance">
            {title}
          </h1>
          {lead ? <p className="mt-2 max-w-(--measure) text-fg-muted">{lead}</p> : null}
        </div>
        {actions ? <div className="flex flex-wrap gap-2">{actions}</div> : null}
        {below ? <div className="basis-full">{below}</div> : null}
      </header>
      {children ? <div className="mt-8">{children}</div> : null}
    </div>
  )
}
