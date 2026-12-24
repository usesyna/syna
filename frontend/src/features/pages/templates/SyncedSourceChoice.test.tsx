import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router'
import { expect, it, vi } from 'vitest'
import type { Schemas } from '@/api/client'
import '@/i18n'
import { SyncedSourceChoice } from './SyncedSourceChoice'

function setup(sources: Schemas['SyncableSource'][]) {
  const client = new QueryClient({ defaultOptions: { queries: { staleTime: Infinity } } })
  client.setQueryData(['syncable-sources', 'p1'], sources)
  const onChange = vi.fn()
  render(
    <QueryClientProvider client={client}>
      <MemoryRouter>
        <SyncedSourceChoice projectId="p1" sourcesPath="/sources" onChange={onChange} />
      </MemoryRouter>
    </QueryClientProvider>,
  )
  return onChange
}

it('takes a source and the items that become rows', async () => {
  const onChange = setup([
    {
      connection_id: 'c1',
      connector_key: 'github',
      name: 'Acme code',
      item_types: { issue: 3, pull_request: 2 },
      level_rank: 30,
    },
    {
      connection_id: 'c2',
      connector_key: 'google_drive',
      name: null,
      item_types: { document: 7, comment: 0 },
      level_rank: null,
    },
  ])
  const user = userEvent.setup()
  const source = screen.getByRole('combobox', { name: 'Source' })
  await user.selectOptions(source, 'GitHub (Acme code)')
  // Nothing to create until something is chosen.
  expect(onChange).toHaveBeenLastCalledWith(null)
  await user.click(screen.getByRole('checkbox', { name: /Pull requests/ }))
  expect(onChange).toHaveBeenLastCalledWith({
    connection_id: 'c1',
    item_types: ['pull_request'],
    level_rank: 30,
    title: 'GitHub: Pull requests',
  })
  await user.click(screen.getByRole('checkbox', { name: /Pull requests/ }))
  expect(onChange).toHaveBeenLastCalledWith(null)
  // The only kind with items is chosen with its source.
  await user.selectOptions(source, 'Google Drive')
  expect(onChange).toHaveBeenLastCalledWith({
    connection_id: 'c2',
    item_types: ['document'],
    level_rank: 0,
    title: 'Google Drive: Documents',
  })
})

it('leads to the sources when the project has none', () => {
  setup([])
  expect(screen.getByRole('link', { name: 'Open the sources' })).toHaveAttribute('href', '/sources')
})
