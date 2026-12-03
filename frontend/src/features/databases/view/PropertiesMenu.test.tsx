import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { useState } from 'react'
import { beforeEach, expect, it, vi } from 'vitest'
import { TooltipProvider } from '@/components/ui/Tooltip'
import i18n from '@/i18n'
import { DatabaseContext } from '../context'
import type { DatabaseContextValue } from '../context'
import { DEFAULT_CONFIG } from '../model/types'
import type { Property } from '../model/types'
import { ViewControlsContext } from '../viewContext'
import type { ViewControls } from '../viewContext'
import { Toolbar } from './Toolbar'

const properties: Property[] = ['title', 'text', 'number', 'date', 'checkbox'].map((type, i) => ({
  id: `p${i}`,
  name: `Field ${i}`,
  type: type as Property['type'],
  config: {},
  deleted_at: null,
}))

function Harness({ updateView }: { updateView: (...args: unknown[]) => void }) {
  // p1 and p3 are shown, as in the view; the rest are hidden.
  const [shown, setShown] = useState(['p0', 'p1', 'p3'])
  const date = '2026-11-21T10:00:00Z'
  const controls = {
    view: {
      id: 'view',
      database_id: 'db',
      name: 'View',
      layout: 'table',
      position: 0,
      filter_revision: 0,
      has_missing_properties: false,
      page_id: null,
      config: {},
      created_at: date,
      updated_at: date,
    },
    config: DEFAULT_CONFIG,
    saved: DEFAULT_CONFIG,
    adhoc: {},
    spec: { group_by: null, search: '', sorts: [] },
    visible: shown.map((id) => properties.find((prop) => prop.id === id)!),
    setAdhoc: vi.fn(),
    saveConfig: vi.fn(),
    setSorts: vi.fn(),
    setFilter: vi.fn(),
    addFilter: vi.fn(),
    filterOpen: false,
    filterSavePending: false,
    setFilterOpen: vi.fn(),
    saveAdhoc: vi.fn(),
    search: '',
  } as unknown as ViewControls
  const context = {
    database: { id: 'db', properties, templates: [], views: [] },
    project: { id: 'project' },
    canEdit: true,
    actions: {
      updateView: (
        _id: string,
        body: Record<string, { property_id: string; visible?: boolean }>,
      ) => {
        updateView(_id, body)
        const change = body.set_property_visibility
        if (change)
          setShown((ids) =>
            change.visible
              ? [...ids, change.property_id]
              : ids.filter((id) => id !== change.property_id),
          )
      },
    },
    cells: { locale: 'en', userName: () => undefined },
    me: { id: 'me' },
    learnUsers: () => {},
  } as unknown as DatabaseContextValue
  return (
    <QueryClientProvider client={new QueryClient()}>
      <TooltipProvider>
        <DatabaseContext.Provider value={context}>
          <ViewControlsContext.Provider value={controls}>
            <Toolbar embedded />
          </ViewControlsContext.Provider>
        </DatabaseContext.Provider>
      </TooltipProvider>
    </QueryClientProvider>
  )
}

beforeEach(async () => {
  await i18n.changeLanguage('en')
})

const names = () =>
  screen.getAllByRole('listitem').map((item) => within(item).getByText(/^Field/).textContent)

it('keeps every property in place while it is shown or hidden', async () => {
  const updateView = vi.fn()
  render(<Harness updateView={updateView} />)
  const user = userEvent.setup()
  await user.click(screen.getByRole('button', { name: /Properties/ }))
  const before = names()
  expect(before).toEqual(['Field 0', 'Field 1', 'Field 3', 'Field 2', 'Field 4'])
  await user.click(screen.getByRole('switch', { name: 'Show Field 1' }))
  expect(screen.getByRole('switch', { name: 'Show Field 1' })).not.toBeChecked()
  await user.click(screen.getByRole('switch', { name: 'Show Field 4' }))
  expect(screen.getByRole('switch', { name: 'Show Field 4' })).toBeChecked()
  expect(names()).toEqual(before)
})

it('shows a property before the next shown one in the list', async () => {
  const updateView = vi.fn()
  render(<Harness updateView={updateView} />)
  const user = userEvent.setup()
  await user.click(screen.getByRole('button', { name: /Properties/ }))
  await user.click(screen.getByRole('switch', { name: 'Show Field 2' }))
  // Listed after Field 3, which is the last shown one: goes to the end.
  expect(updateView).toHaveBeenLastCalledWith('view', {
    set_property_visibility: { property_id: 'p2', visible: true, before_id: null },
  })
  await user.click(screen.getByRole('switch', { name: 'Show Field 1' }))
  await user.click(screen.getByRole('switch', { name: 'Show Field 1' }))
  expect(updateView).toHaveBeenLastCalledWith('view', {
    set_property_visibility: { property_id: 'p1', visible: true, before_id: 'p3' },
  })
})

it('locks the title on', async () => {
  render(<Harness updateView={vi.fn()} />)
  await userEvent.setup().click(screen.getByRole('button', { name: /Properties/ }))
  expect(screen.getByRole('switch', { name: 'Show Field 0' })).toBeDisabled()
})
