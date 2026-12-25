import type { ReactNode } from 'react'

/** The numbered steps of a connection. */
export function Steps({ children }: { children: ReactNode }) {
  return <ol className="grid gap-5">{children}</ol>
}

export function Step({
  number,
  title,
  children,
}: {
  number: number
  title: string
  children?: ReactNode
}) {
  return (
    <li className="grid grid-cols-[1.5rem_minmax(0,1fr)] gap-x-3">
      <span
        aria-hidden
        className="grid size-6 place-items-center rounded-full bg-muted text-xs font-bold text-fg-muted tabular-nums"
      >
        {number}
      </span>
      <div className="grid min-w-0 grid-cols-[minmax(0,1fr)] gap-2">
        <h3 className="leading-6 font-semibold text-fg">{title}</h3>
        {children}
      </div>
    </li>
  )
}
