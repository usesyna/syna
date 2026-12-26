import { useState } from 'react'
import type { ComponentProps, ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { ConfirmDialog } from '@/components/ConfirmDialog'
import { cn } from '@/lib/cn'
import { usePageState } from '../lines/context'
import { LineError } from '../lines/Line'
import { lineAccess, lineDef } from '../lines/registry'
import type { LineAccess, LineId } from '../lines/registry'

/** On a phone a button inside a line is as tall as a finger needs. */
export const touch = 'max-[760px]:h-11'

/** What the person looking may do with a line; 'hidden' also when the search did not find it. */
export function useAccessTo(id: LineId): LineAccess {
  const { viewer, found } = usePageState()
  return found && !found.has(id) ? 'hidden' : lineAccess(lineDef(id), viewer)
}

/** In place of a line whose data could not be read. */
export function LineFailed({
  id,
  query,
}: {
  id: LineId
  query: { error: unknown; refetch: () => unknown }
}) {
  if (useAccessTo(id) === 'hidden') return null
  return <LineError error={query.error} onRetry={() => void query.refetch()} />
}

/** The question before something that cannot be taken back: the way out changes nothing. */
export function Ask(props: Omit<ComponentProps<typeof ConfirmDialog>, 'cancelLabel'>) {
  const { t } = useTranslation('settings')
  return <ConfirmDialog cancelLabel={t('page.keep')} {...props} />
}

/** The things inside an open line: groups, bots, jobs. */
export function Items({ label, children }: { label?: string; children: ReactNode }) {
  return (
    <ul aria-label={label} className="divide-y divide-border">
      {children}
    </ul>
  )
}

/** Items beyond these are shown when asked for. */
const FIRST = 8

/** A list that may be long: the first ones, and a button for the others. */
export function LongItems<T>({
  label,
  of,
  more,
  children,
}: {
  label: string
  of: T[]
  /** What the others are. */
  more: 'people' | 'projects'
  children: (item: T) => ReactNode
}) {
  const { t } = useTranslation('settings')
  const [all, setAll] = useState(false)
  const shown = all || of.length <= FIRST + 2 ? of : of.slice(0, FIRST)
  const count = of.length - shown.length
  return (
    <div>
      <Items label={label}>{shown.map(children)}</Items>
      {count ? (
        <button
          type="button"
          onClick={() => setAll(true)}
          className="min-h-9 cursor-pointer rounded-xs text-sm font-semibold text-fg-muted outline-none hover:text-fg focus-visible:shadow-focus max-[760px]:min-h-11"
        >
          {t(more === 'people' ? 'wsPeople.people.more' : 'wsPeople.origin.more', { count })}
        </button>
      ) : null}
    </div>
  )
}

/** Inside a line that uses the whole width: a name on the left, what it holds on the right. */
export function Pair({ title, children }: { title?: string; children: ReactNode }) {
  return (
    <div className="grid gap-x-4 gap-y-1.5 min-[761px]:@min-[701px]/settings:grid-cols-[var(--line-name)_minmax(0,1fr)]">
      <p className="pt-0.5 text-sm font-semibold empty:hidden min-[761px]:@min-[701px]/settings:pl-8.5 min-[761px]:@min-[701px]/settings:empty:block">
        {title}
      </p>
      <div className="grid min-w-0 content-start gap-1.5">{children}</div>
    </div>
  )
}

export function Item({
  icon,
  title,
  sub,
  end,
  className,
}: {
  icon?: ReactNode
  title: ReactNode
  sub?: ReactNode
  end?: ReactNode
  className?: string
}) {
  return (
    <li className={cn('flex min-h-11 flex-wrap items-center gap-x-3 gap-y-1 py-2', className)}>
      {icon ? <span className="grid size-6 shrink-0 place-items-center">{icon}</span> : null}
      <span className="min-w-0 flex-[1_1_11rem] leading-snug">
        <span className="block text-md wrap-anywhere">{title}</span>
        {sub ? <span className="block text-sm wrap-anywhere text-fg-muted">{sub}</span> : null}
      </span>
      {end ? <span className="flex shrink-0 items-center gap-2">{end}</span> : null}
    </li>
  )
}
