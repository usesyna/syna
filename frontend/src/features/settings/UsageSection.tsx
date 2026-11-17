import { BarChart3 } from 'lucide-react'
import { useState } from 'react'
import type { KeyboardEvent, ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import type { Schemas } from '@/api/client'
import { ListLoading } from '@/components/ListLoading'
import { LoadError } from '@/components/LoadError'
import { StackedField, StackedItem, StackedList } from '@/components/StackedList'
import { Button } from '@/components/ui/Button'
import { EmptyState } from '@/components/ui/EmptyState'
import { SegmentedControl } from '@/components/ui/SegmentedControl'
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '@/components/ui/Table'
import { useCurrentWorkspace } from '@/features/shell/WorkspaceContext'
import { cn } from '@/lib/cn'
import { formatCompact, formatCost, formatDate, formatNumber } from '@/lib/format'
import { NARROW_SCREEN, useMediaQuery } from '@/lib/useMediaQuery'
import { useUsage } from './api'
import { FEATURE_KEYS, fillDays, humanizeFeature, niceMax } from './models'

type Totals = Schemas['UsageTotals']
type Period = '7' | '30' | '90'

export function UsageSection() {
  const { t } = useTranslation('settings')
  const workspace = useCurrentWorkspace()
  const [period, setPeriod] = useState<Period>('30')
  const usage = useUsage(workspace.id, Number(period))

  return (
    <section aria-labelledby="usage-title" className="mt-12">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h2 id="usage-title" className="font-display text-xl font-semibold tracking-heading">
          {t('usage.title')}
        </h2>
        <SegmentedControl<Period>
          label={t('usage.period')}
          value={period}
          onValueChange={setPeriod}
          options={(['7', '30', '90'] as const).map((value) => ({
            value,
            label: t('usage.days', { count: Number(value) }),
          }))}
        />
      </div>
      <p className="mt-1 max-w-(--measure) text-fg-muted">{t('usage.lead')}</p>
      <div className="mt-5">
        {usage.isPending ? (
          <ListLoading rows={4} />
        ) : usage.isError ? (
          <LoadError error={usage.error} onRetry={usage.refetch} className="p-0 sm:p-0" />
        ) : usage.data.total.calls === 0 ? (
          <EmptyState
            icon={BarChart3}
            titleAs="h3"
            title={t('usage.emptyTitle')}
            description={t('usage.emptyBody')}
            className="max-w-none rounded-lg border border-dashed border-border-strong p-6"
          />
        ) : (
          <UsageReport report={usage.data} personal={workspace.kind === 'personal'} />
        )}
      </div>
    </section>
  )
}

function UsageReport({
  report,
  personal,
}: {
  report: Schemas['WorkspaceUsageReport']
  personal: boolean
}) {
  const { t, i18n } = useTranslation('settings')
  const { total } = report
  const language = i18n.language
  return (
    <div className="grid gap-10">
      <dl className="grid grid-cols-2 gap-x-8 gap-y-4 border-y border-border py-4 sm:grid-cols-4">
        <Stat label={t('usage.calls')} value={formatNumber(total.calls, language)} />
        <Stat label={t('usage.input')} value={formatCompact(total.input_tokens, language)} />
        <Stat label={t('usage.output')} value={formatCompact(total.output_tokens, language)} />
        <Stat label={t('usage.cost')} value={<Cost totals={total} />} />
      </dl>
      {total.unpriced_calls > 0 ? (
        <p className="-mt-8 text-xs text-fg-subtle">
          {t('usage.unpriced', { count: total.unpriced_calls })}
        </p>
      ) : null}
      <DailyChart days={fillDays(report.by_day, report.since)} />
      <Breakdown
        title={t('usage.byFeature')}
        nameLabel={t('usage.feature')}
        rows={report.by_feature.map((row) => ({
          key: row.feature,
          name: FEATURE_KEYS[row.feature]
            ? t(`usage.features.${FEATURE_KEYS[row.feature]!}`)
            : humanizeFeature(row.feature),
          totals: row,
        }))}
      />
      {personal ? null : (
        <Breakdown
          title={t('usage.byMember')}
          nameLabel={t('usage.member')}
          rows={report.by_member.map((row) => ({
            key: row.user_id ?? 'system',
            name: row.name ?? (row.user_id ? t('usage.deletedAccount') : t('usage.system')),
            totals: row,
          }))}
        />
      )}
    </div>
  )
}

function Stat({ label, value }: { label: string; value: ReactNode }) {
  return (
    <div className="grid gap-0.5">
      <dt className="text-xs font-semibold text-fg-subtle">{label}</dt>
      <dd className="font-display text-2xl font-semibold tabular-nums">{value}</dd>
    </div>
  )
}

function Cost({ totals }: { totals: Totals }) {
  const { t, i18n } = useTranslation('settings')
  if (totals.cost_usd === null) return <span className="text-fg-subtle">{t('usage.noCost')}</span>
  return <>{formatCost(totals.cost_usd, i18n.language)}</>
}

export function Breakdown({
  title,
  nameLabel,
  rows,
}: {
  title: string
  nameLabel: string
  rows: { key: string; name: string; totals: Totals }[]
}) {
  const { t, i18n } = useTranslation('settings')
  const narrow = useMediaQuery(NARROW_SCREEN)
  const language = i18n.language
  const sorted = [...rows].sort((a, b) => b.totals.calls - a.totals.calls)
  return (
    <section>
      <h3 className="mb-2 font-display text-lg font-semibold tracking-heading">{title}</h3>
      {sorted.length === 0 ? (
        <p className="text-sm text-fg-subtle">{t('usage.none')}</p>
      ) : narrow ? (
        <StackedList>
          {sorted.map((row) => (
            <StackedItem key={row.key} title={<span className="font-medium">{row.name}</span>}>
              <StackedField label={t('usage.calls')}>
                {formatNumber(row.totals.calls, language)}
              </StackedField>
              <StackedField label={t('usage.tokens')}>
                {formatCompact(row.totals.input_tokens + row.totals.output_tokens, language)}
              </StackedField>
              <StackedField label={t('usage.cost')}>
                <Cost totals={row.totals} />
              </StackedField>
            </StackedItem>
          ))}
        </StackedList>
      ) : (
        <div className="relative overflow-x-auto">
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>{nameLabel}</TableHead>
                <TableHead numeric>{t('usage.calls')}</TableHead>
                <TableHead numeric>{t('usage.input')}</TableHead>
                <TableHead numeric>{t('usage.output')}</TableHead>
                <TableHead numeric>{t('usage.cost')}</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {sorted.map((row) => (
                <TableRow key={row.key}>
                  <TableCell className="font-medium text-fg">{row.name}</TableCell>
                  <TableCell variant="num">{formatNumber(row.totals.calls, language)}</TableCell>
                  <TableCell variant="num">
                    {formatNumber(row.totals.input_tokens, language)}
                  </TableCell>
                  <TableCell variant="num">
                    {formatNumber(row.totals.output_tokens, language)}
                  </TableCell>
                  <TableCell variant="num">
                    <Cost totals={row.totals} />
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </div>
      )}
    </section>
  )
}

type Day = Schemas['DayUsage']

/**
 * Calls per day as columns: one series, one axis. Hover or the arrow keys show
 * the day's numbers; the same numbers are available as a table.
 */
function DailyChart({ days }: { days: Day[] }) {
  const { t, i18n } = useTranslation('settings')
  const language = i18n.language
  const [active, setActive] = useState<number | null>(null)
  const [asTable, setAsTable] = useState(false)
  const top = niceMax(Math.max(...days.map((day) => day.calls)))
  const current = active === null ? null : days[active]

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
    } else if (event.key === 'Escape') {
      setActive(null)
    }
  }

  return (
    <section>
      <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
        <h3 className="font-display text-lg font-semibold tracking-heading">{t('usage.byDay')}</h3>
        <Button size="sm" variant="ghost" onClick={() => setAsTable((value) => !value)}>
          {asTable ? t('usage.showChart') : t('usage.showTable')}
        </Button>
      </div>
      {asTable ? (
        <div className="relative max-h-90 overflow-auto">
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>{t('usage.day')}</TableHead>
                <TableHead numeric>{t('usage.calls')}</TableHead>
                <TableHead numeric>{t('usage.tokens')}</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {[...days].reverse().map((day) => (
                <TableRow key={day.day}>
                  <TableCell variant="date">
                    {formatDate(`${day.day}T12:00:00`, language)}
                  </TableCell>
                  <TableCell variant="num">{formatNumber(day.calls, language)}</TableCell>
                  <TableCell variant="num">
                    {formatNumber(day.input_tokens + day.output_tokens, language)}
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </div>
      ) : (
        <div className="grid grid-cols-[auto_1fr] gap-x-2">
          {/* The y axis: the round top and zero. */}
          <div className="flex h-40 flex-col justify-between text-right text-2xs text-fg-subtle tabular-nums">
            <span className="-mt-1.5">{formatNumber(top, language)}</span>
            <span className="-mb-1.5">0</span>
          </div>
          <div
            role="group"
            tabIndex={0}
            aria-label={t('usage.chartLabel')}
            aria-describedby="usage-readout"
            onKeyDown={onKeyDown}
            onBlur={() => setActive(null)}
            onPointerLeave={() => setActive(null)}
            className="relative flex h-40 items-end gap-0.5 rounded-xs border-t border-b border-border"
          >
            {days.map((day, index) => (
              <div
                key={day.day}
                onPointerEnter={() => setActive(index)}
                className="flex h-full min-w-0 flex-1 items-end justify-center"
              >
                <div
                  className={cn(
                    'w-full max-w-6 rounded-t-xs bg-secondary transition-opacity duration-(--duration-fast)',
                    active !== null && active !== index && 'opacity-55',
                  )}
                  style={{ height: `${(day.calls / top) * 100}%` }}
                />
              </div>
            ))}
            {current && active !== null ? (
              <div
                aria-hidden
                className="pointer-events-none absolute bottom-full mb-2 -translate-x-1/2 rounded-sm bg-inverse px-2.5 py-1.5 text-xs whitespace-nowrap text-fg-inverse shadow-tooltip"
                style={{
                  left: `clamp(4rem, ${((active + 0.5) / days.length) * 100}%, calc(100% - 4rem))`,
                }}
              >
                <b className="tabular-nums">{formatNumber(current.calls, language)}</b>{' '}
                {t('usage.callsOn', {
                  count: current.calls,
                  date: formatDate(`${current.day}T12:00:00`, language),
                })}
              </div>
            ) : null}
          </div>
          <span />
          <div className="mt-1 flex justify-between text-2xs text-fg-subtle tabular-nums">
            <span>{formatDate(`${days[0]!.day}T12:00:00`, language)}</span>
            <span>{formatDate(`${days[days.length - 1]!.day}T12:00:00`, language)}</span>
          </div>
          <p id="usage-readout" className="sr-only" aria-live="polite">
            {current
              ? t('usage.readout', {
                  count: current.calls,
                  date: formatDate(`${current.day}T12:00:00`, language),
                  tokens: formatNumber(current.input_tokens + current.output_tokens, language),
                })
              : t('usage.chartHelp')}
          </p>
        </div>
      )}
    </section>
  )
}
