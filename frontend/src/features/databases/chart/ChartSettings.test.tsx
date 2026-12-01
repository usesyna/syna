import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { expect, it, vi } from 'vitest'
import { TooltipProvider } from '@/components/ui/Tooltip'
import i18n from '@/i18n'
import type { Property } from '../model/types'
import { DEFAULT_CHART } from '../model/types'
import { ChartSettings } from './ChartSettings'

const updateView = vi.fn().mockResolvedValue(undefined)
const properties: Property[] = [
  { id: 'date', name: 'Recorded', type: 'date', config: {}, deleted_at: null },
  { id: 'amount', name: 'Amount', type: 'number', config: {}, deleted_at: null },
  { id: 'tags', name: 'Tags', type: 'multi_select', config: {}, deleted_at: null },
]

vi.mock('../context', () => ({
  useDatabaseContext: () => ({ actions: { updateView }, database: { properties } }),
}))
vi.mock('../viewContext', () => ({ useViewControls: () => ({ view: { id: 'chart-view' } }) }))

it.each(['line', 'area'] as const)(
  'saves the running total setting in the %s view',
  async (type) => {
    await i18n.changeLanguage('en')
    const user = userEvent.setup()
    const config = { ...DEFAULT_CHART, type, axis: 'date' }
    render(<ChartSettings config={config} onClose={vi.fn()} embedded={false} />, {
      wrapper: TooltipProvider,
    })

    await user.click(screen.getByRole('switch', { name: 'Running total' }))

    expect(updateView).toHaveBeenLastCalledWith('chart-view', {
      config: { chart: { ...config, running_total: true } },
    })
  },
)

it.each([
  ['X axis', 'axis'],
  ['Split by', 'split'],
])('saves a multi-select property for %s', async (label, dimension) => {
  await i18n.changeLanguage('en')
  const user = userEvent.setup()
  const config = { ...DEFAULT_CHART, type: 'stacked' as const }
  render(<ChartSettings config={config} onClose={vi.fn()} embedded={false} />, {
    wrapper: TooltipProvider,
  })

  await user.selectOptions(screen.getByRole('combobox', { name: label }), 'tags')
  expect(updateView).toHaveBeenLastCalledWith('chart-view', {
    config: { chart: { ...config, [dimension]: 'tags' } },
  })
})

it('does not split a stack by its own axis and clears the split when the axis takes it', async () => {
  await i18n.changeLanguage('en')
  const user = userEvent.setup()
  const config = { ...DEFAULT_CHART, type: 'stacked' as const, axis: 'tags' }
  const { rerender } = render(
    <ChartSettings config={config} onClose={vi.fn()} embedded={false} />,
    { wrapper: TooltipProvider },
  )
  const split = screen.getByRole('combobox', { name: 'Split by' })
  expect(within(split).queryByRole('option', { name: 'Tags' })).not.toBeInTheDocument()

  const splitByTags = { ...config, axis: null, split: 'tags' }
  rerender(<ChartSettings config={splitByTags} onClose={vi.fn()} embedded={false} />)
  await user.selectOptions(screen.getByRole('combobox', { name: 'X axis' }), 'tags')
  expect(updateView).toHaveBeenLastCalledWith('chart-view', {
    config: { chart: { ...splitByTags, axis: 'tags', split: null } },
  })
})

it('shows a split saved by the axis itself as no split', async () => {
  await i18n.changeLanguage('en')
  const config = { ...DEFAULT_CHART, type: 'stacked' as const, axis: 'tags', split: 'tags' }
  render(<ChartSettings config={config} onClose={vi.fn()} embedded={false} />, {
    wrapper: TooltipProvider,
  })
  const split = screen.getByRole('combobox', { name: 'Split by' })
  expect(within(split).getByRole('option', { selected: true })).toHaveTextContent('No split')
})

it('offers median, unique values and a previous-month comparison in a number view', async () => {
  await i18n.changeLanguage('en')
  const user = userEvent.setup()
  const config = { ...DEFAULT_CHART, type: 'number' as const }
  render(<ChartSettings config={config} onClose={vi.fn()} embedded={false} />, {
    wrapper: TooltipProvider,
  })

  expect(screen.getByRole('option', { name: 'Median' })).toBeEnabled()
  const unique = screen.getByRole('option', { name: 'Unique values' })
  await user.selectOptions(screen.getByRole('combobox', { name: 'Value' }), unique)
  expect(updateView).toHaveBeenLastCalledWith('chart-view', {
    config: { chart: { ...config, aggregation: 'count_unique', value: 'amount' } },
  })

  await user.selectOptions(screen.getByRole('combobox', { name: 'Compare' }), 'month')
  expect(updateView).toHaveBeenLastCalledWith('chart-view', {
    config: { chart: { ...config, comparison_date: 'date' } },
  })
})
