import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { expect, it, vi } from 'vitest'
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuTrigger,
} from '@/components/ui/DropdownMenu'
import '@/i18n'
import type { PageOut } from '../api'
import { PageDisplayMenu } from './PageDisplayMenu'

const mutate = vi.hoisted(() => vi.fn())
vi.mock('../api', () => ({ useUpdatePage: () => ({ mutate, isPending: false }) }))

const wide = { value: true, source: 'workspace' as const }

async function open(layout: { value: 'panel'; source: 'database' } | null) {
  const page = {
    id: 'r1',
    display_defaults: {
      full_width: wide,
      show_subpages: wide,
      show_backlinks: wide,
      page_layout: layout,
    },
    display_overrides: {},
  } as PageOut
  render(
    <QueryClientProvider client={new QueryClient()}>
      <DropdownMenu>
        <DropdownMenuTrigger>Menu</DropdownMenuTrigger>
        <DropdownMenuContent>
          <PageDisplayMenu page={page} showWidth />
        </DropdownMenuContent>
      </DropdownMenu>
    </QueryClientProvider>,
  )
  await userEvent.click(screen.getByRole('button', { name: 'Menu' }))
}

it('lets the page of a row place its properties', async () => {
  await open({ value: 'panel', source: 'database' })
  const item = screen.getByRole('menuitem', { name: 'Properties, Default · side panel' })
  item.focus()
  await userEvent.keyboard('{ArrowRight}')
  expect(
    screen.getByRole('menuitemradio', { name: 'Default, Side panel, from the database' }),
  ).toBeChecked()
  await userEvent.click(screen.getByRole('menuitemradio', { name: 'Above the text' }))
  expect(mutate).toHaveBeenCalledWith({ pageId: 'r1', page_layout: 'stacked' }, expect.anything())
})

it('says nothing of properties on other pages', async () => {
  await open(null)
  expect(screen.getByRole('menuitem', { name: /^Width/ })).toBeInTheDocument()
  expect(screen.queryByRole('menuitem', { name: /^Properties/ })).toBeNull()
})
