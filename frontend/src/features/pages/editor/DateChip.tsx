import { BellRing, CalendarDays } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { dateLabel } from './typedDates'

const chip =
  'inline-flex max-w-full items-center gap-1 rounded-sm bg-subtle px-1 align-baseline text-fg-muted'

/** A date named in a text or in a cell. */
export function DateChip({ date, remind = '' }: { date: string; remind?: string }) {
  const { i18n } = useTranslation()
  if (!date) return null
  const Icon = remind ? BellRing : CalendarDays
  return (
    <time dateTime={date} className={chip}>
      <Icon aria-hidden className="size-3.5 shrink-0" />
      {dateLabel(date, i18n.language)}
    </time>
  )
}
