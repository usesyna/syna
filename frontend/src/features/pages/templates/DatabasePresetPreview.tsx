import { CalendarDays, Eye, SlidersHorizontal, Workflow } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import type { components } from '@/api/schema'
import { iconSm } from '@/components/ui/icon'
import { cn } from '@/lib/cn'

type Preset = components['schemas']['DatabasePresetOut']
type Property = Preset['properties'][number]

const head = 'mb-2 flex items-center gap-1.5 text-xs font-semibold text-fg-muted'
const chip = 'rounded-sm border border-border bg-subtle px-2 py-1 text-xs text-fg-muted'

function display(
  property: Property,
  value: Preset['examples'][number]['values'][string] | undefined,
) {
  if (value === undefined) return ''
  if (Array.isArray(value)) return value.join(', ')
  if (property.key === 'progress' && typeof value === 'number') return `${Math.round(value * 100)}%`
  return String(value)
}

function SampleRows({ preset }: { preset: Preset }) {
  const { i18n } = useTranslation()
  const [view] = preset.views
  const grouping = preset.properties.find((property) => property.key === view?.group)
  if (view?.layout === 'board' && grouping) {
    const details = preset.properties.filter(
      (property) => property.key !== 'title' && property !== grouping,
    )
    return (
      <div className="flex gap-2 overflow-x-auto bg-subtle p-2">
        {grouping.options.map((option) => (
          <div key={option} className="w-32 shrink-0 space-y-2">
            <h5 className="px-1 text-xs font-semibold text-fg-muted">{option}</h5>
            {preset.examples
              .filter((row) => row.values[grouping.key] === option)
              .map((row) => (
                <div
                  key={row.title}
                  className="rounded-sm border border-border bg-surface p-2 text-xs"
                >
                  <p className="font-semibold">{row.title}</p>
                  {details.map((property) => {
                    const value = display(property, row.values[property.key])
                    return value ? (
                      <p key={property.key} className="text-fg-muted">
                        {value}
                      </p>
                    ) : null
                  })}
                </div>
              ))}
          </div>
        ))}
      </div>
    )
  }
  if (view?.layout === 'calendar' && view.date) {
    const dateKey = view.date
    const dated = preset.examples
      .flatMap((row) => {
        const date = row.values[dateKey]
        return typeof date === 'string' ? [{ ...row, date }] : []
      })
      .sort((a, b) => a.date.localeCompare(b.date))
    const days = Array.from({ length: 14 }, (_, index) => {
      const date = new Date(`${dated[0]?.date ?? new Date().toISOString().slice(0, 10)}T00:00:00Z`)
      date.setUTCDate(date.getUTCDate() + index)
      return date.toISOString().slice(0, 10)
    })
    const label = new Intl.DateTimeFormat(i18n.language, { weekday: 'short', timeZone: 'UTC' })
    return (
      <div className="overflow-x-auto">
        <div className="grid min-w-88 grid-cols-7 gap-px bg-border">
          {days.slice(0, 7).map((date) => (
            <div key={date} className="bg-subtle px-1 py-1.5 text-center text-xs text-fg-muted">
              {label.format(new Date(date))}
            </div>
          ))}
          {days.map((date) => (
            <div key={date} className="min-h-12 min-w-0 bg-surface p-1 text-xs text-fg-muted">
              <div className="tabular-nums">{Number(date.slice(-2))}</div>
              {dated
                .filter((row) => row.date === date)
                .map((row) => (
                  <div
                    key={row.title}
                    title={row.title}
                    className="truncate rounded-xs bg-secondary-soft px-1 text-secondary-text"
                  >
                    {row.title}
                  </div>
                ))}
            </div>
          ))}
        </div>
      </div>
    )
  }
  const columns = preset.properties.filter(
    (prop) =>
      prop.key !== 'title' && preset.examples.some((row) => row.values[prop.key] !== undefined),
  )
  return (
    <div className="overflow-auto">
      <table className="w-full text-left text-xs">
        <thead className="bg-subtle text-fg-muted">
          <tr>
            <th scope="col" className="px-2 py-2">
              {preset.properties[0]?.name}
            </th>
            {columns.map((column) => (
              <th scope="col" key={column.key} className="px-2 py-2">
                {column.name}
              </th>
            ))}
          </tr>
        </thead>
        <tbody className="text-fg">
          {preset.examples.map((row) => (
            <tr key={row.title} className="border-t border-border">
              <th scope="row" className="px-2 py-2 font-medium">
                {row.title}
              </th>
              {columns.map((column) => {
                const value = display(column, row.values[column.key])
                return (
                  <td key={column.key} className="px-2 py-2 tabular-nums">
                    <span
                      className={cn(
                        column.options.length > 0 && value && 'rounded-xs bg-subtle px-1.5 py-0.5',
                      )}
                    >
                      {value}
                    </span>
                  </td>
                )
              })}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

export function DatabasePresetPreview({
  preset,
  examples,
  onExamplesChange,
}: {
  preset: Preset
  examples: boolean
  onExamplesChange: (value: boolean) => void
}) {
  const { t } = useTranslation('pages')
  return (
    <div className="space-y-4">
      <div>
        <h3 className="font-display text-xl font-semibold tracking-heading">{preset.name}</h3>
        <p className="mt-1 text-sm text-fg-muted">{preset.description}</p>
      </div>
      <section>
        <h4 className={head}>
          <SlidersHorizontal aria-hidden className={iconSm} />
          {t('templates.properties', { count: preset.properties.length })}
        </h4>
        <div className="flex flex-wrap gap-1.5">
          {preset.properties.map((property) => (
            <span key={property.key} className={chip}>
              {property.name}
            </span>
          ))}
        </div>
      </section>
      <section>
        <h4 className={head}>
          <Eye aria-hidden className={iconSm} />
          {t('templates.views', { count: preset.views.length })}
        </h4>
        <div className="overflow-hidden rounded-md border border-border bg-surface">
          <div className="flex gap-3 overflow-x-auto border-b border-border px-2 pt-2 text-xs whitespace-nowrap text-fg-muted">
            {preset.views.map((view, index) => (
              <span
                key={view.name}
                className={cn(
                  'pb-1.5',
                  index === 0 && 'border-b border-secondary font-semibold text-secondary-text',
                )}
              >
                {view.layout === 'calendar' || view.layout === 'timeline' ? (
                  <CalendarDays aria-hidden className="mr-1 inline size-3" />
                ) : null}
                {view.name}
              </span>
            ))}
          </div>
          <SampleRows preset={preset} />
        </div>
      </section>
      <section>
        <h4 className={head}>
          <Workflow aria-hidden className={iconSm} />
          {t('templates.suggestions')}
        </h4>
        <ul className="space-y-1.5 text-xs text-fg-muted">
          {preset.suggestions.map((suggestion) => (
            <li key={suggestion} className="rounded-sm border border-border bg-subtle p-2">
              {suggestion}
            </li>
          ))}
        </ul>
        <p className="mt-1.5 text-xs text-fg-subtle">{t('templates.suggestionsHelp')}</p>
      </section>
      <label className="flex cursor-pointer items-center gap-2 text-sm font-medium">
        <input
          type="checkbox"
          checked={examples}
          onChange={(event) => onExamplesChange(event.target.checked)}
          className="size-4 accent-secondary"
        />
        {t('templates.addExamples')}
      </label>
    </div>
  )
}
