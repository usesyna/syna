import { fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import i18n from '@/i18n'
import type { ChartBucket, ChartConfig, ChartResult } from '../model/types'
import { DEFAULT_CHART } from '../model/types'
import { ChartGraphic } from './ChartGraphic'

function bucket(label: string, value: number, extra: Partial<ChartBucket> = {}): ChartBucket {
  return {
    axis: label,
    axis_label: label,
    series: null,
    series_label: null,
    color: null,
    row_ids: null,
    value,
    ...extra,
  }
}

function chart(type: ChartConfig['type'], buckets: ChartBucket[]): ChartResult {
  return {
    config: { ...DEFAULT_CHART, type },
    buckets,
    axis_name: 'Plan',
    split_name: null,
    split_overlaps: false,
    axis_overlaps: false,
    value_name: null,
    number_format: null,
    precision: null,
    comparison_delta: null,
    error: null,
  }
}

describe('database charts', () => {
  it.each(['bar', 'line', 'area', 'donut'] as const)(
    'renders readable values and opens the selected mark by keyboard in the %s layout',
    async (type) => {
      await i18n.changeLanguage('en')
      const alpha = bucket('Standard', 4, { color: 'blue' })
      const beta = bucket('Premium', type === 'donut' ? 3 : -3, { color: 'yellow' })
      const open = vi.fn()
      render(<ChartGraphic title="Plans" chart={chart(type, [alpha, beta])} onSelect={open} />)

      const mark = screen.getByRole('button', { name: `Premium · ${beta.value}` })
      fireEvent.focus(mark)
      expect(screen.getByText('Open rows')).toBeInTheDocument()
      fireEvent.keyDown(mark, { key: 'Enter' })
      expect(open).toHaveBeenCalledExactlyOnceWith(beta)
    },
  )

  it('rejects signed donut values and renders the same buckets in a bar chart', () => {
    const buckets = [bucket('Income', 100), bucket('Refunds', -100)]
    const open = vi.fn()
    const { rerender } = render(
      <ChartGraphic title="Revenue" chart={chart('donut', buckets)} onSelect={open} />,
    )
    expect(screen.getByRole('status')).toHaveTextContent(
      'Donut charts require values of zero or greater.',
    )
    expect(screen.queryAllByRole('button')).toHaveLength(0)

    rerender(<ChartGraphic title="Revenue" chart={chart('bar', buckets)} onSelect={open} />)
    expect(screen.queryByRole('status')).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Income · 100' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Refunds · -100' })).toBeInTheDocument()
  })

  it('labels stacked series and opens the individual segment', () => {
    const paid = bucket('November', 12, { series: 'paid', series_label: 'Paid' })
    const pending = bucket('November', 8, { series: 'pending', series_label: 'Pending' })
    const open = vi.fn()
    render(
      <ChartGraphic
        title="Invoices"
        chart={{ ...chart('stacked', [paid, pending]), split_name: 'Status' }}
        onSelect={open}
      />,
    )
    expect(screen.getByRole('list', { name: 'Chart legend' })).toHaveTextContent('Paid')
    fireEvent.click(screen.getByRole('button', { name: 'November · Pending · 8' }))
    expect(open).toHaveBeenCalledExactlyOnceWith(pending)
  })

  it('fills every option colour and the series without one from defined CSS variables', () => {
    const web = bucket('To do', 2, { series: 'web', series_label: 'Web', color: 'orange' })
    const empty = bucket('To do', 3, { series: null, series_label: null })
    const { container } = render(
      <ChartGraphic
        title="Tasks"
        chart={{ ...chart('stacked', [web, empty]), split_name: 'Tags' }}
      />,
    )
    const fills = [...container.querySelectorAll('rect')].map((rect) => rect.getAttribute('fill'))
    expect(fills).toEqual(['var(--identity-5)', 'var(--color-info)'])
    const swatches = container.querySelectorAll<HTMLElement>('li span[aria-hidden]')
    expect([...swatches].map((swatch) => swatch.style.background)).toEqual(fills)
    // Only raw identity tokens and role tokens exist at runtime, never the theme aliases.
    expect(fills.join(' ')).not.toContain('--color-identity')
  })

  it('shows segment values instead of a stack total when a row sits in several series', () => {
    const config = { ...DEFAULT_CHART, type: 'stacked' as const, show_values: true }
    const buckets = [
      bucket('To do', 30, { series: 'web', series_label: 'Web' }),
      bucket('To do', 50, { series: 'mobile', series_label: 'Mobile' }),
    ]
    const base = { ...chart('stacked', buckets), config, split_name: 'Tags' }
    const { container, rerender } = render(<ChartGraphic title="Tasks" chart={base} />)
    const labels = () => [...container.querySelectorAll('svg text')].map((text) => text.textContent)
    expect(labels()).toContain('80')

    rerender(<ChartGraphic title="Tasks" chart={{ ...base, split_overlaps: true }} />)
    expect(labels()).not.toContain('80')
    expect(labels()).toEqual(expect.arrayContaining(['30', '50']))

    // Gains and losses add up to their net.
    const signed = [
      bucket('To do', 30, { series: 'web', series_label: 'Web' }),
      bucket('To do', -20, { series: 'mobile', series_label: 'Mobile' }),
    ]
    rerender(<ChartGraphic title="Tasks" chart={{ ...base, buckets: signed }} />)
    // Axis ticks aside, the only value printed is the net total.
    const printed = () =>
      [...container.querySelectorAll('svg text.font-semibold')].map((text) => text.textContent)
    expect(printed()).toEqual(['10'])

    // Averages of two series are not parts of one whole either.
    const average = { ...config, aggregation: 'average' as const, value: 'points' }
    rerender(<ChartGraphic title="Tasks" chart={{ ...base, config: average }} />)
    expect(labels()).not.toContain('80')
    expect(labels()).toEqual(expect.arrayContaining(['30', '50']))
  })

  it('notes that totals can exceed the row count when rows fall in several buckets', () => {
    const note = /when counting rows, totals can exceed the number of rows/
    const base = chart('bar', [bucket('Design', 1), bucket('Review', 2)])
    const { rerender } = render(<ChartGraphic title="Tasks" chart={base} />)
    expect(screen.queryByText(note)).not.toBeInTheDocument()

    rerender(<ChartGraphic title="Tasks" chart={{ ...base, axis_overlaps: true }} />)
    expect(screen.getByText(note)).toBeInTheDocument()

    rerender(<ChartGraphic title="Tasks" chart={{ ...base, split_overlaps: true }} />)
    expect(screen.getByText(note)).toBeInTheDocument()
  })

  it('formats the single number with the measure’s currency and precision', () => {
    render(
      <ChartGraphic
        title="Revenue"
        chart={{
          ...chart('number', [bucket('Total', 1200.5)]),
          config: { ...DEFAULT_CHART, type: 'number', aggregation: 'sum' },
          value_name: 'Amount',
          axis_name: null,
          number_format: 'euro',
          precision: 2,
          comparison_delta: 20.25,
        }}
      />,
    )
    expect(screen.getByText('€1,200.50')).toBeInTheDocument()
    expect(screen.getByText('+€20.25 vs. previous month')).toBeInTheDocument()
    expect(screen.getByText('Sum of Amount')).toBeInTheDocument()
  })
})
