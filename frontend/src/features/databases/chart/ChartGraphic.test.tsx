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
    value_name: null,
    number_format: null,
    precision: null,
    error: null,
  }
}

describe('database charts', () => {
  it.each(['bar', 'line', 'area', 'donut'] as const)(
    'renders readable values and opens the selected mark by keyboard in the %s layout',
    async (type) => {
      await i18n.changeLanguage('en')
      const alpha = bucket('Standard', 4, { color: 'blue' })
      const beta = bucket('Premium', -3, { color: 'yellow' })
      const open = vi.fn()
      render(<ChartGraphic title="Plans" chart={chart(type, [alpha, beta])} onSelect={open} />)

      const mark = screen.getByRole('button', { name: 'Premium · -3' })
      fireEvent.focus(mark)
      expect(screen.getByText('Open rows')).toBeInTheDocument()
      fireEvent.keyDown(mark, { key: 'Enter' })
      expect(open).toHaveBeenCalledExactlyOnceWith(beta)
    },
  )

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
        }}
      />,
    )
    expect(screen.getByText('€1,200.50')).toBeInTheDocument()
    expect(screen.getByText('Sum of Amount')).toBeInTheDocument()
  })
})
