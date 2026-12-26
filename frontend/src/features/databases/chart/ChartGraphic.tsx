import { useEffect, useRef, useState } from 'react'
import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { cn } from '@/lib/cn'
import type { ChartBucket, ChartResult } from '../model/types'
import { DEFAULT_CHART, showChartValues } from '../model/types'
import { formatNumber } from '../model/values'

// Role tokens and raw identity tokens: only these exist as CSS variables at runtime.
const PALETTE = [
  '--color-secondary-text',
  '--color-info',
  '--color-warning',
  '--identity-2',
  '--identity-4',
  '--identity-6',
]
const OPTION_COLORS: Record<string, string> = {
  gray: '--color-fg-subtle',
  brown: '--identity-3',
  orange: '--identity-5',
  yellow: '--color-warning',
  green: '--color-success',
  blue: '--color-info',
  purple: '--identity-4',
  pink: '--identity-2',
  red: '--color-danger-text',
}

function color(bucket: ChartBucket, index: number) {
  const option = bucket.color ? OPTION_COLORS[bucket.color] : undefined
  return `var(${option ?? PALETTE[index % PALETTE.length]})`
}

interface Datum {
  bucket: ChartBucket
  label: string
  amount: string
  color: string
}

function Mark({
  datum,
  select,
  hover,
  children,
}: {
  datum: Datum
  select?: (bucket: ChartBucket) => void
  hover: (datum: Datum | null) => void
  children: ReactNode
}) {
  return (
    <g
      role={select ? 'button' : 'img'}
      tabIndex={0}
      aria-label={`${datum.label} · ${datum.amount}`}
      className={cn(
        'outline-none hover:opacity-80 focus-visible:opacity-80',
        select && 'cursor-pointer',
      )}
      onClick={select ? () => select(datum.bucket) : undefined}
      onKeyDown={
        select
          ? (event) => {
              if (event.key !== 'Enter' && event.key !== ' ') return
              event.preventDefault()
              select(datum.bucket)
            }
          : undefined
      }
      onPointerEnter={() => hover(datum)}
      onPointerLeave={() => hover(null)}
      onFocus={() => hover(datum)}
      onBlur={() => hover(null)}
    >
      {children}
    </g>
  )
}

interface PlotProps {
  data: Datum[]
  select?: (bucket: ChartBucket) => void
  hover: (datum: Datum | null) => void
  showValues: boolean
}

function Donut({ data, select, hover, showValues }: PlotProps) {
  const radius = 76
  const circle = 2 * Math.PI * radius
  const scale = Math.max(...data.map(({ bucket }) => bucket.value ?? 0)) || 1
  const sizes = data.map(({ bucket }) => (bucket.value ?? 0) / scale)
  const total = sizes.reduce((sum, value) => sum + value, 0)
  let offset = 0
  const segments = []
  for (const [index, datum] of data.entries()) {
    const length = total ? (sizes[index]! / total) * circle : 0
    if (length > 0) segments.push({ datum, length, start: offset })
    offset += length
  }
  return (
    <svg viewBox="0 0 212 212" className="aspect-square w-52 max-w-full shrink-0 overflow-visible">
      <circle
        cx={106}
        cy={106}
        r={radius}
        fill="none"
        stroke="var(--color-border)"
        strokeWidth={32}
      />
      {segments.map(({ datum, length, start }) => {
        const gap = length < circle ? Math.min(3, length / 3) : 0
        const angle = ((start + length / 2) / circle) * Math.PI * 2
        return (
          <Mark key={datum.bucket.axis ?? ''} datum={datum} select={select} hover={hover}>
            <circle
              cx={106}
              cy={106}
              r={radius}
              fill="none"
              stroke={datum.color}
              strokeWidth={34}
              strokeDasharray={`${length - gap} ${circle - length + gap}`}
              strokeDashoffset={-start}
              transform="rotate(-90 106 106)"
            />
            {showValues && length >= 36 ? (
              <text
                x={106 + Math.sin(angle) * radius}
                y={106 - Math.cos(angle) * radius}
                dominantBaseline="central"
                textAnchor="middle"
                className="pointer-events-none fill-fg text-xs font-semibold [paint-order:stroke] [stroke:var(--color-surface)] [stroke-width:3px]"
              >
                {datum.amount}
              </text>
            ) : null}
          </Mark>
        )
      })}
    </svg>
  )
}

function plotTicks(low: number, high: number) {
  const interval = (high - low) / 4
  const magnitude = 10 ** Math.floor(Math.log10(interval))
  const step = ([1, 2, 2.5, 5, 10].find((size) => size * magnitude >= interval) ?? 10) * magnitude
  const start = Math.floor(low / step)
  const end = Math.ceil(high / step)
  return Array.from({ length: end - start + 1 }, (_, index) => (index + start) * step)
}

function Cartesian({
  data,
  select,
  hover,
  showValues,
  kind,
  labelOf,
  format,
  locale,
  additive,
}: PlotProps & {
  kind: 'bar' | 'stacked' | 'line' | 'area'
  labelOf: (bucket: ChartBucket) => string
  format: (value: number) => string
  locale: string
  additive: boolean
}) {
  const viewport = useRef<HTMLDivElement>(null)
  const [available, setAvailable] = useState(0)
  useEffect(() => {
    const element = viewport.current
    if (!element) return
    const observer = new ResizeObserver(([entry]) => setAvailable(entry?.contentRect.width ?? 0))
    observer.observe(element)
    return () => observer.disconnect()
  }, [])
  const categories = new Map<string | null | undefined, Datum[]>()
  for (const datum of data) {
    const key = datum.bucket.axis
    const group = categories.get(key)
    if (group) group.push(datum)
    else categories.set(key, [datum])
  }
  const left = 54
  const top = 22
  const bottom = 232
  const width = Math.max(280, available, left + 22 + categories.size * 76)
  const stepX = (width - left - 18) / categories.size
  const line = kind === 'line' || kind === 'area'
  const scale = Math.max(0, ...data.map(({ bucket }) => Math.abs(bucket.value ?? 0))) || 1
  const points = [...categories.values()].map((group, index) => {
    let negative = 0
    let positive = 0
    const bars = group.map((datum) => {
      const value = datum.bucket.value === null ? null : datum.bucket.value / scale
      const base = (value ?? 0) < 0 ? negative : positive
      const end = base + (value ?? 0)
      if ((value ?? 0) < 0) negative = end
      else positive = end
      return { datum, base, end, value }
    })
    return {
      bars,
      positive,
      negative,
      x: left + stepX * (index + 0.5),
      label: labelOf(group[0]!.bucket),
    }
  })
  const low = Math.min(0, ...points.map((point) => point.negative))
  const high = Math.max(0, ...points.map((point) => point.positive))
  const ticks = plotTicks(low, high || (low === 0 ? 1 : 0))
  const min = ticks[0]!
  const max = ticks[ticks.length - 1]!
  const y = (value: number) => bottom - ((value - min) / (max - min)) * (bottom - top)
  const zero = y(0)
  const barWidth = Math.min(58, stepX * 0.56)
  const tickFormat = new Intl.NumberFormat(locale, {
    notation: 'compact',
    maximumFractionDigits: 2,
  })

  const runs: { x: number; y: number }[][] = []
  let run: { x: number; y: number }[] = []
  if (line) {
    for (const point of points) {
      const current = point.bars[0]?.value
      if (current != null) run.push({ x: point.x, y: y(current) })
      else if (run.length) {
        runs.push(run)
        run = []
      }
    }
    if (run.length) runs.push(run)
  }
  return (
    <div ref={viewport} className="overflow-x-auto">
      <svg width={width} height={260} viewBox={`0 0 ${width} 260`} className="block">
        {ticks.map((tick) => (
          <g key={tick}>
            <line
              x1={left}
              x2={width - 8}
              y1={y(tick)}
              y2={y(tick)}
              className={tick === 0 ? 'stroke-border-strong' : 'stroke-border'}
            />
            <text
              x={left - 8}
              y={y(tick)}
              dominantBaseline="central"
              textAnchor="end"
              className="fill-fg-subtle text-xs tabular-nums"
            >
              {tickFormat.format(
                Math.max(-Number.MAX_VALUE, Math.min(Number.MAX_VALUE, tick * scale)),
              )}
            </text>
          </g>
        ))}
        {runs.map((series) => {
          const first = series[0]!
          const last = series[series.length - 1]!
          const path = series.map((point) => `${point.x},${point.y}`).join(' L ')
          const fill = data[0]!.color
          return (
            <g key={first.x}>
              {kind === 'area' ? (
                <path
                  d={`M ${first.x},${zero} L ${path} L ${last.x},${zero} Z`}
                  fill={fill}
                  fillOpacity={0.18}
                />
              ) : null}
              <path
                d={`M ${path}`}
                stroke={fill}
                strokeWidth={2}
                strokeLinejoin="round"
                fill="none"
              />
            </g>
          )
        })}
        {points.map(({ x, bars, label, positive, negative }) => {
          const maxLabel = Math.floor(stepX / 7)
          const end = positive || negative
          // Segments that are not parts of one whole (a row in two series, averages) have no total.
          const showTotal = kind === 'stacked' && additive && bars.some((bar) => bar.value !== null)
          // The label sits at the tallest edge but says the net of the stack.
          const edgeLabel = format(
            Math.max(-Number.MAX_VALUE, Math.min(Number.MAX_VALUE, (positive + negative) * scale)),
          )
          return (
            <g key={x}>
              <text x={x} y={253} textAnchor="middle" className="fill-fg-muted text-xs font-medium">
                <title>{label}</title>
                {label.length > maxLabel ? `${label.slice(0, maxLabel - 1)}…` : label}
              </text>
              {bars.map(({ datum, base, end, value }) => {
                if (value === null) return null
                const endY = y(end)
                return (
                  <Mark key={datum.bucket.series ?? ''} datum={datum} select={select} hover={hover}>
                    {line ? (
                      <>
                        <circle cx={x} cy={endY} r={11} fill="transparent" />
                        <circle
                          cx={x}
                          cy={endY}
                          r={4}
                          fill={datum.color}
                          className="stroke-surface"
                          strokeWidth={1.5}
                        />
                      </>
                    ) : (
                      <rect
                        x={x - barWidth / 2}
                        y={Math.min(y(base), endY) - (value === 0 ? 1 : 0)}
                        width={barWidth}
                        height={Math.max(value === 0 ? 3 : 0, Math.abs(endY - y(base)))}
                        rx={kind === 'bar' ? 3 : 0}
                        fill={datum.color}
                      />
                    )}
                    {showValues && kind === 'stacked' && !additive ? (
                      Math.abs(endY - y(base)) >= 16 ? (
                        <text
                          x={x}
                          y={(endY + y(base)) / 2}
                          dominantBaseline="central"
                          textAnchor="middle"
                          className="pointer-events-none fill-fg text-xs font-semibold tabular-nums [paint-order:stroke] [stroke:var(--color-surface)] [stroke-width:3px]"
                        >
                          {datum.amount}
                        </text>
                      ) : null
                    ) : showValues && !showTotal ? (
                      <text
                        x={x}
                        y={endY + (value < 0 ? 13 : -8)}
                        textAnchor="middle"
                        className="fill-fg text-xs font-semibold tabular-nums"
                      >
                        {datum.amount}
                      </text>
                    ) : null}
                  </Mark>
                )
              })}
              {showValues && showTotal ? (
                <text
                  x={x}
                  y={y(end) + (end < 0 ? 13 : -8)}
                  textAnchor="middle"
                  className="fill-fg text-xs font-semibold tabular-nums"
                >
                  {edgeLabel}
                </text>
              ) : null}
            </g>
          )
        })}
      </svg>
    </div>
  )
}

export function ChartGraphic({
  title,
  chart,
  onSelect,
  untitled = false,
}: {
  title: string
  /** The title stands above the chart already, as in a page. */
  untitled?: boolean
  chart: ChartResult
  onSelect?: (bucket: ChartBucket) => void
}) {
  const { t, i18n } = useTranslation('databases')
  const [hot, setHot] = useState<Datum | null>(null)
  const config = { ...DEFAULT_CHART, ...chart.config }
  const type = config.type
  const isDonut = type === 'donut'
  const isNumber = type === 'number'
  const error =
    chart.error ??
    (isDonut && chart.buckets.some((bucket) => (bucket.value ?? 0) < 0) ? 'negative_donut' : null)
  const delta = chart.comparison_delta
  const showValues = showChartValues(config)
  const locale = i18n.resolvedLanguage ?? i18n.language
  const format = (value: number) =>
    formatNumber(
      value,
      { format: chart.number_format ?? 'number_with_commas', precision: chart.precision },
      locale,
    )
  const dateFormat = new Intl.DateTimeFormat(locale, {
    timeZone: 'UTC',
    ...(config.date_bucket === 'month'
      ? { month: 'short', year: 'numeric' }
      : { month: 'short', day: 'numeric', year: 'numeric' }),
  })
  const labelFor = (
    key: string | null | undefined,
    label: string | null | undefined,
    name: string | null | undefined,
  ) => {
    if (key == null) return name != null ? t('chart.noValue') : t('chart.allRows')
    if (label != null) return label || t('untitled')
    return dateFormat.format(new Date(`${key}T00:00:00Z`))
  }
  const axisOf = (bucket: ChartBucket) => labelFor(bucket.axis, bucket.axis_label, chart.axis_name)
  const seriesKeys = new Map<string | null | undefined, number>()
  const data = chart.buckets.map((bucket, index) => {
    const series = labelFor(bucket.series, bucket.series_label, chart.split_name)
    if (!seriesKeys.has(bucket.series)) seriesKeys.set(bucket.series, seriesKeys.size)
    return {
      bucket,
      label: chart.split_name ? `${axisOf(bucket)} · ${series}` : axisOf(bucket),
      amount: bucket.value === null ? t('chart.noValue') : format(bucket.value),
      color: color(
        bucket,
        chart.split_name
          ? seriesKeys.get(bucket.series)!
          : isDonut || config.type === 'bar'
            ? index
            : 0,
      ),
    }
  })
  const series = new Map<string, { label: string; color: string; amount?: string }>()
  for (const datum of data) {
    if (isDonut || chart.split_name) {
      const key = (isDonut ? datum.bucket.axis : datum.bucket.series) ?? ''
      series.set(key, {
        label: isDonut
          ? datum.label
          : labelFor(datum.bucket.series, datum.bucket.series_label, chart.split_name),
        color: datum.color,
        amount: isDonut ? datum.amount : undefined,
      })
    }
  }
  const legend =
    config.show_legend && series.size ? (
      <ul
        aria-label={t('chart.legend')}
        className={cn(
          'flex gap-x-4 gap-y-2 text-xs text-fg-muted',
          isDonut ? 'flex-col' : 'flex-wrap',
        )}
      >
        {[...series].map(([key, entry]) => (
          <li key={key} className="flex items-center gap-2 wrap-break-word">
            <span
              aria-hidden
              className="size-2.5 shrink-0 rounded-xs"
              style={{ background: entry.color }}
            />
            {entry.label}
            {entry.amount ? <strong className="ms-auto tabular-nums">{entry.amount}</strong> : null}
          </li>
        ))}
      </ul>
    ) : null
  const description = [
    config.aggregation === 'count'
      ? t('chart.aggregations.count')
      : t('chart.ofMeasure', {
          aggregation: t(`chart.aggregations.${config.aggregation}`),
          property: chart.value_name ?? t('chart.noValue'),
        }),
    chart.axis_name ? t('chart.byProperty', { property: chart.axis_name }) : null,
    chart.split_name ? t('chart.splitBy', { property: chart.split_name }) : null,
    config.running_total ? t('chart.runningTotal') : null,
  ]
    .filter(Boolean)
    .join(' · ')

  return (
    <figure className="relative grid min-w-0 gap-3" aria-label={title}>
      <figcaption className="flex flex-wrap items-start justify-between gap-x-4 gap-y-2">
        <div className="min-w-0">
          {untitled ? null : (
            <h2 className="font-display text-lg font-semibold tracking-heading text-fg">{title}</h2>
          )}
          <div className="text-xs text-fg-muted">{description}</div>
        </div>
        {isDonut ? null : legend}
      </figcaption>
      {error ? (
        <div role="status" className="py-8 text-sm text-fg-muted">
          {t(`chart.errors.${error}`)}
        </div>
      ) : !data.some((datum) => datum.bucket.value !== null) ? (
        <div role="status" className="py-8 text-sm text-fg-muted">
          {t('chart.empty')}
        </div>
      ) : isNumber ? (
        <div className="grid gap-2">
          <div className="font-display text-4xl leading-none font-semibold tracking-display text-fg tabular-nums">
            {data[0]?.amount}
          </div>
          {delta != null ? (
            <div className="text-sm text-fg-muted tabular-nums">
              {t('chart.monthDelta', { value: `${delta > 0 ? '+' : ''}${format(delta)}` })}
            </div>
          ) : null}
        </div>
      ) : isDonut ? (
        <div className="flex flex-wrap items-center gap-4">
          <Donut data={data} select={onSelect} hover={setHot} showValues={showValues} />
          {legend}
          {data.every((datum) => !datum.bucket.value) ? (
            <div className="text-sm text-fg-muted">{t('chart.zeroSlices')}</div>
          ) : null}
        </div>
      ) : (
        <Cartesian
          data={data}
          select={onSelect}
          hover={setHot}
          showValues={showValues}
          kind={type}
          labelOf={axisOf}
          format={format}
          locale={locale}
          // Only counts and sums of rows in one series each add up to the stack.
          additive={
            !chart.split_overlaps &&
            (config.aggregation === 'count' || config.aggregation === 'sum')
          }
        />
      )}
      {!error && (chart.axis_overlaps || chart.split_overlaps) ? (
        <div className="text-xs text-fg-subtle">{t('chart.overlapNote')}</div>
      ) : null}
      {!error &&
      hot &&
      data.some((datum) => datum.label === hot.label && datum.amount === hot.amount) ? (
        <div
          aria-hidden
          className="pointer-events-none absolute end-0 top-12 z-10 grid max-w-full gap-1 rounded-md bg-inverse px-3 py-2 text-xs text-fg-inverse shadow-control"
        >
          <span className="wrap-break-word">{hot.label}</span>
          <strong className="tabular-nums">{hot.amount}</strong>
          {onSelect ? <span>{t('chart.openRows')}</span> : null}
        </div>
      ) : null}
    </figure>
  )
}
