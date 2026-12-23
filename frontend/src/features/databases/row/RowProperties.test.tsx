import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, expect, it, vi } from 'vitest'
import i18n from '@/i18n'
import { DatabaseContext } from '../context'
import type { DatabaseContextValue } from '../context'
import type { Property, Row } from '../model/types'
import { RowProperties } from './RowProperties'

vi.mock('../automation/RowAutomationHistory', () => ({ RowAutomationHistory: () => null }))

const text = (id: string, on_page?: Property['on_page']): Property => ({
  id,
  name: id,
  type: 'text',
  config: {},
  deleted_at: null,
  on_page,
})

function show(properties: Property[], values: Record<string, unknown>) {
  const updateProperty = vi.fn()
  const context = {
    database: { id: 'db', properties },
    canEdit: true,
    actions: { updateProperty },
    openRow: vi.fn(),
    cells: { locale: 'en', userName: () => undefined },
  } as unknown as DatabaseContextValue
  render(
    <DatabaseContext.Provider value={context}>
      <RowProperties row={{ id: 'r', level_rank: 0, values } as unknown as Row} editable />
    </DatabaseContext.Provider>,
  )
  return updateProperty
}

beforeEach(() => i18n.changeLanguage('en'))

it('folds away the properties hidden on the page, and those hidden while empty', async () => {
  show([text('Auto'), text('Hidden', 'hidden'), text('Filled', 'when_filled')], { Hidden: 'x' })
  expect(screen.getByRole('button', { name: 'Auto' })).toBeVisible()
  expect(screen.queryByRole('button', { name: 'Hidden' })).toBeNull()
  expect(screen.queryByRole('button', { name: 'Filled' })).toBeNull()
  await userEvent.setup().click(screen.getByRole('button', { name: '2 more properties' }))
  expect(screen.getByRole('button', { name: 'Hidden' })).toBeVisible()
  expect(screen.getByRole('button', { name: 'Filled' })).toBeVisible()
})

it('changes when the pages show a property from its name', async () => {
  const update = show([text('Notes')], {})
  const user = userEvent.setup()
  await user.click(screen.getByRole('button', { name: 'When to show Notes' }))
  await user.click(await screen.findByRole('menuitemradio', { name: 'Always hidden' }))
  expect(update).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({ id: 'Notes' }), {
    on_page: 'hidden',
  })
})
