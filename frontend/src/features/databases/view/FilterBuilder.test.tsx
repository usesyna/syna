import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, expect, it, vi } from 'vitest'
import { TooltipProvider } from '@/components/ui/Tooltip'
import i18n from '@/i18n'
import type { FilterNode, Property } from '../model/types'
import { FilterBuilder } from './FilterBuilder'

const OLD_BRIEF = '0b5e3c1a-6f2d-4c8e-9a71-3d2f5b8e4c10'
// More pages than the first results hold, most recently changed first.
const recent = Array.from({ length: 30 }, (_, index) => ({
  id: `page-${index}`,
  title: `Note ${index}`,
  icon: null,
}))

const linkablePages = vi.hoisted(() => vi.fn())
const linkablePagesById = vi.hoisted(() => vi.fn())

vi.mock('../api', async (original) => ({
  ...(await original<typeof import('../api')>()),
  linkablePages,
  linkablePagesById,
}))

const properties: Property[] = [
  { id: 'title', name: 'Name', type: 'title', config: {}, deleted_at: null },
  { id: 'docs', name: 'Docs', type: 'page', config: {}, deleted_at: null },
]

vi.mock('../context', () => ({
  useDatabaseContext: () => ({ database: { id: 'db', properties }, members: [], me: { id: 'me' } }),
}))

beforeEach(async () => {
  await i18n.changeLanguage('en')
  linkablePages.mockReset()
  linkablePagesById.mockReset()
  linkablePages.mockImplementation(async (_database: string, search: string) =>
    search ? [{ id: OLD_BRIEF, title: 'Old brief', icon: null }] : recent,
  )
  linkablePagesById.mockImplementation(async (_database: string, ids: string[]) =>
    ids.includes(OLD_BRIEF) ? [{ id: OLD_BRIEF, title: 'Old brief', icon: null }] : [],
  )
})

function renderFilter(value: string, onChange = vi.fn()) {
  const filter: FilterNode = { property: 'docs', operator: 'contains', value }
  render(
    <QueryClientProvider client={new QueryClient()}>
      <TooltipProvider>
        <FilterBuilder filter={filter} onChange={onChange} />
      </TooltipProvider>
    </QueryClientProvider>,
  )
  return onChange
}

it('shows a page chosen earlier that is not among the first results', async () => {
  renderFilter(OLD_BRIEF)

  expect(await screen.findByRole('option', { name: 'Old brief', selected: true })).toBeTruthy()
  expect(linkablePagesById).toHaveBeenCalledWith('db', [OLD_BRIEF], expect.anything())
  expect(screen.getAllByRole('option', { name: /^Note / })).toHaveLength(30)
})

it('finds an older page by title and chooses it', async () => {
  const user = userEvent.setup()
  const change = renderFilter('')
  await screen.findAllByRole('option', { name: /^Note / })

  await user.type(screen.getByRole('searchbox', { name: 'Search pages' }), 'old')
  const option = await screen.findByRole('option', { name: 'Old brief' })
  expect(linkablePages).toHaveBeenLastCalledWith('db', 'old', expect.anything())
  await user.selectOptions(screen.getByRole('combobox', { name: 'Value' }), option)
  expect(change).toHaveBeenLastCalledWith({
    and: [{ property: 'docs', operator: 'contains', value: OLD_BRIEF }],
  })
})

it('keeps a page the reader cannot read as restricted', async () => {
  renderFilter('(hidden page)')

  expect(
    await screen.findByRole('option', { name: 'Restricted page', selected: true }),
  ).toBeTruthy()
  expect(linkablePagesById).not.toHaveBeenCalled()
})
