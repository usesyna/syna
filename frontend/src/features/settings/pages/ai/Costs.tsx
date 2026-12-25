import { useId, useState } from 'react'
import type { KeyboardEvent } from 'react'
import { useTranslation } from 'react-i18next'
import type { Schemas } from '@/api/client'
import { LoadError } from '@/components/LoadError'
import { SegmentedControl } from '@/components/ui/SegmentedControl'
import { Skeleton } from '@/components/ui/Skeleton'
import { cn } from '@/lib/cn'
import { formatNumber } from '@/lib/format'
import { Help } from '../../lines/controls'

/*
 * What the AI costs, for one workspace or for the whole server: the page asks for the numbers
 * and passes them here.
 */

type Totals = Schemas['UsageTotals']
type Day = Schemas['DayUsage']
export type Period = '7' | '30' | '90'

const PERIODS: Period[] = ['7', '30', '90']
/** Rows shown one by one; the rest are added up. */
const MOST_ROWS = 6

export interface CostRow {
  key: string
  name: string
  totals: Totals
}

/** One way to divide the cost: by what, by person, by workspace. */
export interface CostCut {
  id: string
  label: string
  rows: CostRow[]
  /** Names the rows that do not fit, such as "3 more people". Without it all are shown. */
  others?: (count: number) => string
}

export interface CostReport {
  total: Totals
  /** One entry for each day, oldest first. Without it there is no chart and no table. */
  days?: Day[]
  cuts: CostCut[]
}

export function useDollars(): (value: number) => string {
  const { i18n } = useTranslation('settings')
  return (value) =>
    new Intl.NumberFormat(i18n.language, {
      style: 'currency',
      currency: 'USD',
      currencyDisplay: 'narrowSymbol',
      maximumFractionDigits: value > 0 && value < 0.01 ? 4 : 2,
    }).format(value)
}

/** "About $41.20 in the last 30 days", for the closed line. */
export function useCostValue(): (total: Totals, period: Period) => string {
  const { t, i18n } = useTranslation('settings')
  const dollars = useDollars()
  return (total, period) => {
    if (!total.calls) return t('wsAi.cost.nothing')
    // Nothing used has a known price: the requests are all there is to say.
    if (total.cost_usd === null)
      return t('wsAi.cost.valueRequests', {
        count: total.calls,
        formatted: formatNumber(total.calls, i18n.language),
        days: period,
      })
    return t('wsAi.cost.value', { cost: dollars(total.cost_usd), days: period })
  }
}

/** The period, the chart of the days, and who or what used it. */
export function Costs({
  period,
  onPeriod,
  report,
  error,
  onRetry,
}: {
  period: Period
  onPeriod: (period: Period) => void
  /** Undefined while it loads. */
  report: CostReport | undefined
  error?: unknown
  onRetry?: () => void
}) {
  const { t } = useTranslation('settings')
  return (
    <div className="grid grid-cols-[minmax(0,1fr)] gap-4">
      <SegmentedControl<Period>
        className="w-fit max-[760px]:[&>button]:h-11 max-[760px]:[&>button]:px-3"
        label={t('wsAi.cost.period')}
        value={period}
        onValueChange={onPeriod}
        options={PERIODS.map((value) => ({
          value,
          label: t('wsAi.cost.days', { count: Number(value) }),
        }))}
      />
      {error ? (
        <LoadError error={error} onRetry={onRetry} className="p-0 sm:p-0" />
      ) : !report ? (
        <Skeleton className="h-44" />
      ) : report.total.calls === 0 ? (
        <p className="text-fg-muted">{t('wsAi.cost.nothing')}</p>
      ) : (
        <Report report={report} />
      )}
    </div>
  )
}

function Report({ report }: { report: CostReport }) {
  const { t, i18n } = useTranslation('settings')
  const { total, days, cuts } = report
  const [view, setView] = useState(cuts[0]?.id ?? 'table')
  const views = [
    ...cuts.map((cut) => ({ value: cut.id, label: cut.label })),
    ...(days ? [{ value: 'table', label: t('wsAi.cost.asTable') }] : []),
  ]
  const cut = cuts.find((item) => item.id === view)
  const amount = (tokens: number, form: 'millionRead' | 'millionWritten') =>
    tokens >= 1_000_000
      ? t(`wsAi.cost.${form}`, {
          value: new Intl.NumberFormat(i18n.language, { maximumFractionDigits: 1 }).format(
            tokens / 1_000_000,
          ),
        })
      : formatNumber(tokens, i18n.language)
  return (
    <>
      {days ? <DayChart days={days} total={total.calls} /> : null}
      <div className="grid grid-cols-[minmax(0,1fr)] gap-3">
        {views.length > 1 ? (
          <SegmentedControl
            className="w-fit max-[760px]:[&>button]:h-11 max-[760px]:[&>button]:px-3"
            label={t('wsAi.cost.view')}
            value={view}
            onValueChange={setView}
            options={views}
          />
        ) : null}
        {cut ? <Bars cut={cut} /> : days ? <DayTable days={days} /> : null}
      </div>
      <div className="grid gap-1">
        {total.unpriced_calls > 0 ? (
          <Help>
            {t('wsAi.cost.unpriced', {
              count: total.unpriced_calls,
              formatted: formatNumber(total.unpriced_calls, i18n.language),
            })}
          </Help>
        ) : null}
        <Help>
          {t('wsAi.cost.estimate', {
            read: amount(total.input_tokens, 'millionRead'),
            written: amount(total.output_tokens, 'millionWritten'),
          })}
        </Help>
      </div>
    </>
  )
}

function useDayName() {
  const { t, i18n } = useTranslation('settings')
  const now = new Date()
  // The server counts the days in UTC.
  const today = now.toISOString().slice(0, 10)
  return (day: string) =>
    day === today
      ? t('wsAi.cost.today')
      : new Intl.DateTimeFormat(i18n.language, { day: 'numeric', month: 'long' }).format(
          new Date(`${day}T12:00:00`),
        )
}

/** The requests of each day. Hovering or the arrow keys say the numbers of one, above it. */
function DayChart({ days, total }: { days: Day[]; total: number }) {
  const { t, i18n } = useTranslation('settings')
  const dollars = useDollars()
  const dayName = useDayName()
  const readout = useId()
  const [active, setActive] = useState<number | null>(null)
  const top = Math.max(1, ...days.map((day) => day.calls))
  const current = active === null ? undefined : days[active]
  const number = (value: number) => formatNumber(value, i18n.language)

  function onKeyDown(event: KeyboardEvent) {
    const last = days.length - 1
    const moves: Record<string, number> = {
      ArrowRight: Math.min(last, (active ?? -1) + 1),
      ArrowLeft: Math.max(0, (active ?? last + 1) - 1),
      Home: 0,
      End: last,
    }
    if (event.key in moves) {
      event.preventDefault()
      setActive(moves[event.key]!)
    } else if (event.key === 'Escape' && active !== null) {
      event.preventDefault()
      setActive(null)
    }
  }

  return (
    <div>
      <p
        id={readout}
        aria-live="polite"
        className="mb-1.5 min-h-5 text-sm text-fg-muted first-letter:uppercase"
      >
        {current
          ? current.cost_usd === null
            ? t('wsAi.cost.dayRequests', {
                count: current.calls,
                formatted: number(current.calls),
                day: dayName(current.day),
              })
            : t('wsAi.cost.day', {
                count: current.calls,
                formatted: number(current.calls),
                day: dayName(current.day),
                cost: dollars(current.cost_usd),
              })
          : t('wsAi.cost.all', { count: total, formatted: number(total) })}
      </p>
      <div
        role="group"
        tabIndex={0}
        aria-label={t('wsAi.cost.chart')}
        aria-describedby={readout}
        onKeyDown={onKeyDown}
        onBlur={() => setActive(null)}
        onPointerLeave={() => setActive(null)}
        className={cn(
          'flex h-26 items-end rounded-xs border-b border-border-strong outline-none focus-visible:shadow-focus',
          days.length > 31 ? 'gap-px' : 'gap-0.5',
        )}
      >
        {days.map((day, index) => (
          <div
            key={day.day}
            onPointerEnter={() => setActive(index)}
            className="flex h-full min-w-0 flex-1 items-end"
          >
            <div
              className={cn(
                'w-full rounded-t-xs bg-secondary',
                active === null ? 'opacity-85' : active !== index && 'opacity-50',
              )}
              // A day with a few requests beside busy ones is still a day with some.
              style={{ height: day.calls ? `max(2px, ${(day.calls / top) * 100}%)` : 0 }}
            />
          </div>
        ))}
      </div>
      <div className="mt-1 flex justify-between text-xs text-fg-subtle">
        <span>{dayName(days[0]!.day)}</span>
        <span>{dayName(days[days.length - 1]!.day)}</span>
      </div>
    </div>
  )
}

function DayTable({ days }: { days: Day[] }) {
  const { t, i18n } = useTranslation('settings')
  const dollars = useDollars()
  const dayName = useDayName()
  const head = 'sticky top-0 bg-raised py-1.5 text-sm font-semibold text-fg-muted'
  return (
    <div
      tabIndex={0}
      role="region"
      aria-label={t('wsAi.cost.chart')}
      className="max-h-80 overflow-y-auto rounded-xs outline-none focus-visible:shadow-focus"
    >
      <table className="w-full border-collapse text-sm">
        <thead>
          <tr>
            <th scope="col" className={cn(head, 'text-left')}>
              {t('wsAi.cost.columns.day')}
            </th>
            <th scope="col" className={cn(head, 'text-right')}>
              {t('wsAi.cost.columns.requests')}
            </th>
            <th scope="col" className={cn(head, 'pr-1 text-right')}>
              {t('wsAi.cost.columns.cost')}
            </th>
          </tr>
        </thead>
        <tbody>
          {[...days].reverse().map((day) => (
            <tr key={day.day} className="border-t border-border">
              <th scope="row" className="py-1.5 text-left font-normal first-letter:uppercase">
                {dayName(day.day)}
              </th>
              <td className="text-right tabular-nums">{formatNumber(day.calls, i18n.language)}</td>
              <td className="pr-1 text-right tabular-nums">
                {day.cost_usd === null ? t('wsAi.cost.unknown') : dollars(day.cost_usd)}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

function add(a: Totals, b: Totals): Totals {
  return {
    calls: a.calls + b.calls,
    input_tokens: a.input_tokens + b.input_tokens,
    output_tokens: a.output_tokens + b.output_tokens,
    cost_usd:
      a.cost_usd === null && b.cost_usd === null ? null : (a.cost_usd ?? 0) + (b.cost_usd ?? 0),
    unpriced_calls: a.unpriced_calls + b.unpriced_calls,
  }
}

/** Adds up rows that share a key. */
export function mergeRows(rows: CostRow[]): CostRow[] {
  const merged = new Map<string, CostRow>()
  for (const row of rows) {
    const known = merged.get(row.key)
    merged.set(row.key, known ? { ...known, totals: add(known.totals, row.totals) } : row)
  }
  return [...merged.values()]
}

/** Each row with its cost and a bar, the dearest first. */
function Bars({ cut }: { cut: CostCut }) {
  const { t, i18n } = useTranslation('settings')
  const dollars = useDollars()
  const sorted = [...cut.rows].sort(
    (a, b) =>
      (b.totals.cost_usd ?? 0) - (a.totals.cost_usd ?? 0) || b.totals.calls - a.totals.calls,
  )
  const cutAt = cut.others && sorted.length > MOST_ROWS ? MOST_ROWS - 1 : sorted.length
  const rest = sorted.slice(cutAt)
  const rows = rest.length
    ? [
        ...sorted.slice(0, cutAt),
        {
          key: 'others',
          name: cut.others!(rest.length),
          totals: rest.map((row) => row.totals).reduce(add),
        },
      ]
    : sorted
  const top = Math.max(...rows.map((row) => row.totals.cost_usd ?? 0))
  return (
    <ul aria-label={cut.label} className="grid grid-cols-[minmax(0,1fr)] gap-2.5 text-sm">
      {rows.map((row) => (
        <li key={row.key} className="grid grid-cols-[minmax(0,1fr)_auto] gap-x-3 gap-y-1">
          <span className="wrap-anywhere">{row.name}</span>
          <span className="text-fg-muted tabular-nums">
            {row.totals.cost_usd === null
              ? t('wsAi.cost.requests', {
                  count: row.totals.calls,
                  formatted: formatNumber(row.totals.calls, i18n.language),
                })
              : dollars(row.totals.cost_usd)}
          </span>
          <span aria-hidden className="col-span-full block h-2">
            <span
              className="block h-full min-w-0.5 rounded-r-xs bg-secondary"
              style={{ width: top ? `${((row.totals.cost_usd ?? 0) / top) * 100}%` : 0 }}
            />
          </span>
        </li>
      ))}
    </ul>
  )
}
