import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { expect, it, vi } from 'vitest'
import { TooltipProvider } from '@/components/ui/Tooltip'
import i18n from '@/i18n'
import { DatabaseContext, type DatabaseContextValue } from '../context'
import type { Property } from '../model/types'
import { PropertyDialog } from './PropertyDialog'

vi.mock('../api', async (original) => ({
  ...(await original<typeof import('../api')>()),
  useDatabase: () => ({
    data: { id: 'target', properties: [{ id: 'title', type: 'title', name: 'Name', config: {} }] },
  }),
}))

it('edits and saves a three-level aggregate filter without dropping its siblings', async () => {
  await i18n.changeLanguage('en')
  const user = userEvent.setup()
  const leaf = (value: string) => ({ property: 'title', operator: 'contains', value })
  const filter = {
    and: [leaf('outer'), { or: [leaf('middle'), { and: [leaf('remove'), leaf('keep')] }] }],
  }
  const prop: Property = {
    id: 'total',
    name: 'Total',
    type: 'rollup',
    deleted_at: null,
    config: {
      relation_property_id: 'links',
      target_property_id: 'title',
      function: 'count',
      filter,
    },
  }
  const updateProperty = vi.fn().mockResolvedValue(true)
  const context = {
    database: {
      properties: [
        { id: 'links', name: 'Links', type: 'relation', config: { database_id: 'target' } },
      ],
    },
    actions: { updateProperty },
    members: [],
    me: { id: 'me' },
  } as unknown as DatabaseContextValue
  render(
    <TooltipProvider>
      <DatabaseContext.Provider value={context}>
        <PropertyDialog target={prop} onClose={vi.fn()} />
      </DatabaseContext.Provider>
    </TooltipProvider>,
  )
  // The filter opens under a chevron of the app, not the marker of the browser.
  const summary = screen.getByText('Only count related rows that match')
  expect(summary).toHaveClass('list-none')
  expect(summary.querySelector('svg')).toHaveClass('lucide-chevron-down')
  await user.type(screen.getByDisplayValue('keep'), ' edited')
  await user.click(screen.getAllByRole('button', { name: i18n.t('databases:filter.remove') })[2]!)
  await user.click(screen.getByRole('button', { name: i18n.t('databases:property.save') }))
  expect(updateProperty).toHaveBeenCalledWith(prop, {
    config: {
      ...prop.config,
      filter: { and: [leaf('outer'), { or: [leaf('middle'), { and: [leaf('keep edited')] }] }] },
    },
  })
})

it('says why the property waits while a condition of its filter has no value', async () => {
  await i18n.changeLanguage('en')
  const prop: Property = {
    id: 'total',
    name: 'Total',
    type: 'rollup',
    deleted_at: null,
    config: {
      relation_property_id: 'links',
      target_property_id: 'title',
      function: 'count',
      filter: { and: [{ property: 'title', operator: 'contains', value: null }] },
    },
  }
  const context = {
    database: {
      properties: [
        { id: 'links', name: 'Links', type: 'relation', config: { database_id: 'target' } },
      ],
    },
    actions: { updateProperty: vi.fn() },
    members: [],
    me: { id: 'me' },
  } as unknown as DatabaseContextValue
  render(
    <TooltipProvider>
      <DatabaseContext.Provider value={context}>
        <PropertyDialog target={prop} onClose={vi.fn()} />
      </DatabaseContext.Provider>
    </TooltipProvider>,
  )
  expect(screen.getByRole('button', { name: i18n.t('databases:property.save') })).toBeDisabled()
  expect(
    screen.getByText('Give each condition a value, or remove it, to save the property.'),
  ).toBeVisible()
})
