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
