import {
  AreaChart,
  BarChart3,
  ChartColumnStacked,
  Hash,
  LineChart,
  Lock,
  PieChart,
  X,
} from 'lucide-react'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { IconButton } from '@/components/ui/Button'
import { Switch } from '@/components/ui/Checkbox'
import { Dialog, DialogContent, DialogDescription, DialogHeader } from '@/components/ui/Dialog'
import { Select } from '@/components/ui/Input'
import { cn } from '@/lib/cn'
import { PHONE, useMediaQuery } from '@/lib/useMediaQuery'
import { useDatabaseContext } from '../context'
import type { ChartConfig, Property } from '../model/types'
import { CHART_DIMENSIONS, CHART_MEASURES, showChartValues } from '../model/types'
import { useViewControls } from '../viewContext'

const TYPES = {
  bar: BarChart3,
  stacked: ChartColumnStacked,
  line: LineChart,
  area: AreaChart,
  donut: PieChart,
  number: Hash,
} as const
const CHART_TYPES = Object.keys(TYPES) as ChartConfig['type'][]

function PropertySelect({
  label,
  value,
  properties,
  empty,
  onChange,
}: {
  label: string
  value: string | null
  properties: Property[]
  empty?: string
  onChange: (value: string | null) => void
}) {
  const { t } = useTranslation('databases')
  return (
    <Select
      aria-label={label}
      value={value ?? ''}
      onChange={(event) => onChange(event.target.value || null)}
    >
      {empty !== undefined ? <option value="">{empty}</option> : null}
      {value && !properties.some((prop) => prop.id === value) ? (
        <option value={value} disabled>
          {t('chart.unavailableProperty')}
        </option>
      ) : null}
      {properties.map((prop) => (
        <option value={prop.id} key={prop.id}>
          {prop.name}
        </option>
      ))}
    </Select>
  )
}

export function ChartSettings({
  config,
  onClose,
  embedded,
}: {
  config: ChartConfig
  onClose: () => void
  embedded: boolean
}) {
  const { t } = useTranslation('databases')
  const { database, actions } = useDatabaseContext()
  const { view } = useViewControls()
  const phone = useMediaQuery(PHONE)
  const [saving, setSaving] = useState(false)
  const dimensions = database.properties.filter((prop) => CHART_DIMENSIONS.has(prop.type))
  const measures = database.properties.filter((prop) => CHART_MEASURES.has(prop.type))
  const dates = dimensions.filter((prop) => prop.type === 'date')
  const runningTotalAllowed = (settings: ChartConfig) =>
    (settings.type === 'line' || settings.type === 'area') &&
    dates.some((prop) => prop.id === settings.axis) &&
    (settings.aggregation === 'count' || settings.aggregation === 'sum')
  const date = dimensions.some(
    (prop) =>
      prop.type === 'date' &&
      (prop.id === config.axis || (config.type === 'stacked' && prop.id === config.split)),
  )
  const axisLabel = config.type === 'donut' ? t('chart.slices') : t('chart.axis')
  const save = async (patch: Partial<ChartConfig>) => {
    const next = { ...config, ...patch }
    // A removed or converted property can be repaired independently of the other fields.
    if (!dimensions.some((prop) => prop.id === next.axis)) next.axis = null
    if (!dimensions.some((prop) => prop.id === next.split)) next.split = null
    if (next.split === next.axis) next.split = null
    if (!measures.some((prop) => prop.id === next.value)) {
      next.value = null
      next.aggregation = 'count'
    }
    if (!runningTotalAllowed(next)) next.running_total = false
    if (next.type !== 'number' || !dates.some((prop) => prop.id === next.comparison_date)) {
      next.comparison_date = null
    }
    setSaving(true)
    try {
      await actions.updateView(view.id, { config: { chart: next } })
    } finally {
      setSaving(false)
    }
  }

  const fields = (
    <fieldset disabled={saving} className="min-w-0 divide-y divide-glass-divider">
      <div className="p-4" role="group" aria-label={t('chart.type')}>
        <p className="mb-2 text-xs font-semibold text-fg-muted">{t('chart.type')}</p>
        <div className="grid grid-cols-3 gap-1.5">
          {CHART_TYPES.map((type) => {
            const Icon = TYPES[type]
            return (
              <button
                type="button"
                key={type}
                aria-pressed={config.type === type}
                onClick={() => void save({ type })}
                className="grid justify-items-center gap-1 rounded-md border border-border-control bg-glass-control px-1 py-2 text-xs font-medium text-fg-muted hover:bg-glass-hover focus-visible:shadow-focus focus-visible:outline-none aria-pressed:border-secondary-text aria-pressed:bg-secondary-soft aria-pressed:text-secondary-text"
              >
                <Icon aria-hidden className="size-5" strokeWidth={1.5} />
                {t(`chart.types.${type}`)}
              </button>
            )
          })}
        </div>
      </div>
      <div className="grid gap-2 p-4">
        <p className="text-xs font-semibold text-fg-muted">{t('chart.data')}</p>
        {config.type !== 'number' ? (
          <label className="grid grid-cols-[5rem_minmax(0,1fr)] items-center gap-2 text-sm">
            <span>{axisLabel}</span>
            <PropertySelect
              label={axisLabel}
              value={config.axis}
              properties={dimensions}
              empty={t('chart.allRows')}
              onChange={(axis) => void save({ axis })}
            />
          </label>
        ) : null}
        {config.type === 'stacked' ? (
          <label className="grid grid-cols-[5rem_minmax(0,1fr)] items-center gap-2 text-sm">
            <span>{t('chart.split')}</span>
            <PropertySelect
              label={t('chart.split')}
              // A split by the axis itself, saved before that was refused, reads as none.
              value={config.split === config.axis ? null : config.split}
              properties={dimensions.filter((prop) => prop.id !== config.axis)}
              empty={t('chart.noSplit')}
              onChange={(split) => void save({ split })}
            />
          </label>
        ) : null}
        {config.type !== 'number' && date ? (
          <label className="grid grid-cols-[5rem_minmax(0,1fr)] items-center gap-2 text-sm">
            <span>{t('chart.dateBucket')}</span>
            <Select
              value={config.date_bucket}
              onChange={(event) =>
                void save({ date_bucket: event.target.value as ChartConfig['date_bucket'] })
              }
            >
              {(['day', 'week', 'month'] as const).map((unit) => (
                <option key={unit} value={unit}>
                  {t(`chart.intervals.${unit}`)}
                </option>
              ))}
            </Select>
          </label>
        ) : null}
        <label className="grid grid-cols-[5rem_minmax(0,1fr)] items-center gap-2 text-sm">
          <span>{t('chart.value')}</span>
          <Select
            value={config.aggregation}
            onChange={(event) => {
              const aggregation = event.target.value as ChartConfig['aggregation']
              const value = measures.find((prop) => prop.id === config.value) ?? measures[0]
              void save({ aggregation, value: value?.id ?? null })
            }}
          >
            {(['count', 'count_unique', 'sum', 'average', 'median', 'min', 'max'] as const).map(
              (aggregation) => (
                <option
                  key={aggregation}
                  value={aggregation}
                  disabled={!measures.length && aggregation !== 'count'}
                >
                  {t(`chart.aggregations.${aggregation}`)}
                </option>
              ),
            )}
          </Select>
        </label>
        {config.aggregation !== 'count' ? (
          <label className="grid grid-cols-[5rem_minmax(0,1fr)] items-center gap-2 text-sm">
            <span>{t('chart.measure')}</span>
            <PropertySelect
              label={t('chart.measure')}
              value={config.value}
              properties={measures}
              onChange={(value) => void save({ value })}
            />
          </label>
        ) : null}
        {config.type === 'line' || config.type === 'area' ? (
          <div className="grid gap-1">
            <label className="flex min-h-7 items-center justify-between gap-2 text-sm">
              {t('chart.runningTotal')}
              <Switch
                checked={config.running_total}
                disabled={!runningTotalAllowed(config)}
                onCheckedChange={(running_total) => void save({ running_total })}
              />
            </label>
            {!runningTotalAllowed(config) ? (
              <p className="text-xs text-fg-muted">{t('chart.runningTotalRequirements')}</p>
            ) : null}
          </div>
        ) : null}
        {config.type === 'number' ? (
          <label className="grid grid-cols-[5rem_minmax(0,1fr)] items-center gap-2 text-sm">
            <span>{t('chart.compare')}</span>
            <Select
              value={config.comparison_date ? 'month' : ''}
              onChange={(event) =>
                void save({ comparison_date: event.target.value ? (dates[0]?.id ?? null) : null })
              }
            >
              <option value="">{t('chart.noComparison')}</option>
              <option value="month" disabled={!dates.length}>
                {t('chart.previousMonth')}
              </option>
            </Select>
          </label>
        ) : null}
        {config.type === 'number' && config.comparison_date ? (
          <label className="grid grid-cols-[5rem_minmax(0,1fr)] items-center gap-2 text-sm">
            <span>{t('chart.comparisonDate')}</span>
            <PropertySelect
              label={t('chart.comparisonDate')}
              value={config.comparison_date}
              properties={dates}
              onChange={(comparison_date) => void save({ comparison_date })}
            />
          </label>
        ) : null}
      </div>
      {config.type === 'number' ? null : (
        <div className="grid gap-2 p-4">
          <p className="text-xs font-semibold text-fg-muted">{t('chart.appearance')}</p>
          <label className="flex min-h-7 items-center justify-between gap-2 text-sm">
            {t('chart.showValues')}
            <Switch
              checked={showChartValues(config)}
              onCheckedChange={(show_values) => void save({ show_values })}
            />
          </label>
          <label className="flex min-h-7 items-center justify-between gap-2 text-sm">
            {t('chart.showLegend')}
            <Switch
              checked={config.show_legend}
              onCheckedChange={(show_legend) => void save({ show_legend })}
            />
          </label>
        </div>
      )}
    </fieldset>
  )
  const note = (
    <p className="flex gap-2 border-t border-glass-divider p-4 text-xs leading-snug text-fg-muted">
      <Lock aria-hidden className="size-3.5 shrink-0" />
      {t('chart.access')}
    </p>
  )
  if (phone) {
    return (
      <Dialog
        open
        onOpenChange={(open) => {
          if (!open) onClose()
        }}
      >
        <DialogContent className="top-auto right-0 bottom-0 left-0 max-h-[85dvh] w-full max-w-none translate-x-0 translate-y-0 overflow-y-auto rounded-b-none">
          <DialogHeader title={t('layouts.chart')} className="pb-2" />
          <DialogDescription className="sr-only">{t('chart.access')}</DialogDescription>
          {fields}
          {note}
        </DialogContent>
      </Dialog>
    )
  }
  return (
    <aside
      aria-label={t('layouts.chart')}
      className={cn('glass rounded-lg text-fg', embedded && 'min-w-0')}
    >
      <header className="flex items-center justify-between gap-2 border-b border-glass-divider px-4 py-2">
        <h2 className="font-display font-semibold">{t('layouts.chart')}</h2>
        <IconButton size="sm" label={t('chart.close')} icon={<X aria-hidden />} onClick={onClose} />
      </header>
      {fields}
      {note}
    </aside>
  )
}
