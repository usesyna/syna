import type { ReactNode } from 'react'

/** A value that asks for a look. The words say what is wrong: the dot only makes it seen. */
export function Alarm({ children }: { children: ReactNode }) {
  return (
    <span className="flex items-baseline gap-2">
      <span aria-hidden className="size-1.75 shrink-0 -translate-y-px rounded-full bg-accent" />
      <span className="min-w-0">{children}</span>
    </span>
  )
}

export function Command({ children }: { children: string }) {
  return (
    <code className="rounded-xs bg-muted px-1.5 py-0.5 font-mono text-[0.9em] text-fg">
      {children}
    </code>
  )
}

/** A small table of numbers: the first column says what the row is. */
export function Numbers({
  label,
  columns,
  rows,
}: {
  label: string
  columns: string[]
  rows: { key: string; name: ReactNode; cells: ReactNode[] }[]
}) {
  return (
    <table aria-label={label} className="w-full border-collapse text-sm">
      <thead>
        <tr className="text-fg-muted">
          {columns.map((column, index) => (
            <th
              key={column}
              scope="col"
              className={`py-1.5 align-bottom font-semibold ${index ? 'pl-3 text-right' : 'text-left'}`}
            >
              {column}
            </th>
          ))}
        </tr>
      </thead>
      <tbody>
        {rows.map((row) => (
          <tr key={row.key} className="border-t border-border">
            <th scope="row" className="py-1.5 text-left font-regular wrap-anywhere">
              {row.name}
            </th>
            {row.cells.map((cell, index) => (
              <td key={index} className="py-1.5 pl-3 text-right whitespace-nowrap tabular-nums">
                {cell}
              </td>
            ))}
          </tr>
        ))}
      </tbody>
    </table>
  )
}

export function Facts({ facts }: { facts: { name: string; value: ReactNode }[] }) {
  return (
    <dl className="grid grid-cols-[auto_minmax(0,1fr)] gap-x-5 gap-y-1.5 text-sm">
      {facts.map(({ name, value }) => (
        <div key={name} className="contents">
          <dt className="text-fg-subtle">{name}</dt>
          <dd className="wrap-anywhere tabular-nums">{value}</dd>
        </div>
      ))}
    </dl>
  )
}
