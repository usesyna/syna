import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { useState } from 'react'
import { afterEach, expect, it, vi } from 'vitest'
import { queryKeys } from '@/api/hooks'
import type { MemoryItem } from './api'
import type { MemoryFilters } from './filters'
import type { MemoryListProps } from './MemoryList'
import { MoveImportsAction } from './MoveImportsAction'
import { SelectableMemoryList } from './SelectableMemoryList'

vi.mock('@/features/shell/WorkspaceContext', () => ({ useCurrentWorkspace: () => ({ id: 'ws' }) }))
vi.mock('@/features/sources/api', () => ({
  useConnections: () => ({ data: [{ id: 'connection', name: 'Tracker' }] }),
}))
// Render the row controls without the virtual scroller, which needs browser geometry.
vi.mock('./MemoryList', () => ({
  MemoryList: ({ items, checkbox }: MemoryListProps) =>
    items.map((item, index) => <div key={item.id}>{checkbox?.(item, index)}</div>),
}))

afterEach(() => vi.unstubAllGlobals())

/** The page holds whether imports are being selected, across changes of its filters. */
function Page({ filters, items }: { filters: MemoryFilters; items: MemoryItem[] }) {
  const [selecting, setSelecting] = useState(false)
  return (
    <SelectableMemoryList
      key={JSON.stringify(filters)}
      projectId="source"
      userId="user"
      filters={filters}
      items={items}
      selectedId={null}
      hrefFor={() => '#'}
      scrollElement={null}
      selecting={selecting}
      onSelectingChange={setSelecting}
    />
  )
}

function setup(settings = false, filters: MemoryFilters = { mine: true, source: 'github' }) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  client.setQueryData(queryKeys.me, {
    user: { id: 'user' },
    workspaces: [{ id: 'ws', name: 'Team' }],
  })
  client.setQueryData(queryKeys.projects('ws'), [
    { id: 'source', name: 'Source', role: 'editor' },
    { id: 'target', name: 'Destination', role: 'editor' },
    { id: 'readonly', name: 'Read only', role: 'viewer' },
  ])
  const fetch = vi
    .fn<(request: Request) => Promise<Response>>()
    .mockResolvedValue(Response.json({ moved: 2 }))
  vi.stubGlobal('fetch', fetch)
  const items = ['one', 'two', 'pushed'].map(
    (id) =>
      ({
        id,
        title: id,
        project_id: 'source',
        kind: 'source',
        // Written through the ingest API, not imported by a connection: it stays.
        ...(id === 'pushed'
          ? { source_type: 'ingest', connection_id: null }
          : { source_type: 'github', connection_id: 'connection' }),
      }) as MemoryItem,
  )
  const view = render(
    <QueryClientProvider client={client}>
      {settings ? (
        <MoveImportsAction
          workspaceId="ws"
          scope={{ connectionId: 'connection' }}
          summary="Tracker"
        />
      ) : (
        <Page filters={filters} items={items} />
      )}
    </QueryClientProvider>,
  )
  const refilter = (next: MemoryFilters) =>
    view.rerender(
      <QueryClientProvider client={client}>
        <Page filters={next} items={items} />
      </QueryClientProvider>,
    )
  return { user: userEvent.setup(), fetch, refilter }
}

it.each(['individual', 'matching', 'connection', 'settings'])(
  'confirms the %s request before moving',
  async (mode) => {
    const { user, fetch } = setup(mode === 'settings')
    if (mode !== 'settings') {
      await user.click(screen.getByRole('button', { name: 'Select imports' }))
      expect(screen.queryByRole('checkbox', { name: 'Select pushed' })).toBeNull()
      if (mode === 'individual') {
        expect(screen.getByRole('button', { name: 'Move to…' })).toBeDisabled()
        for (const box of screen.getAllByRole('checkbox')) await user.click(box)
      } else {
        await user.selectOptions(screen.getByRole('combobox', { name: 'Select imports' }), mode)
        expect(screen.getAllByRole('checkbox')).toHaveLength(2)
        expect(screen.queryByRole('checkbox', { name: 'Select pushed' })).toBeNull()
      }
    }
    await user.click(screen.getByRole('button', { name: 'Move to…' }))
    expect(screen.queryByRole('option', { name: 'Read only' })).toBeNull()
    if (mode !== 'settings') expect(screen.queryByRole('option', { name: 'Source' })).toBeNull()
    await user.selectOptions(
      screen.getByRole('combobox', { name: 'Destination project' }),
      'target',
    )
    await user.click(screen.getByRole('button', { name: 'Continue' }))
    expect(screen.getByText(/Move this selection to Destination\?/)).toBeVisible()
    expect(fetch).not.toHaveBeenCalled()
    await user.click(screen.getByRole('button', { name: /^Move$/ }))
    await waitFor(() => expect(fetch).toHaveBeenCalledTimes(1))
    const request = fetch.mock.calls[0]![0]
    expect(new URL(request.url).pathname).toBe(
      mode === 'settings'
        ? '/api/v1/connections/connection/memory/items/move'
        : '/api/v1/projects/source/memory/items/move',
    )
    const selection = {
      individual: { item_ids: ['one', 'two'] },
      matching: { filters: { author_user_id: 'user', source_type: 'github' } },
      connection: { connection_id: 'connection' },
      settings: {},
    }
    expect(await request.json()).toEqual({
      target_project_id: 'target',
      ...selection[mode as keyof typeof selection],
    })
  },
)

it('does not offer every search match as a selection', async () => {
  const { user } = setup(false, { q: 'update' })
  await user.click(screen.getByRole('button', { name: 'Select imports' }))
  const modes = screen.getByRole('combobox', { name: 'Select imports' })
  expect(within(modes).queryByRole('option', { name: /matching the current filters/ })).toBeNull()
  expect(within(modes).getByRole('option', { name: 'All imports from Tracker' })).toBeVisible()
})

it('keeps selecting when the filters change, with a new selection', async () => {
  const { user, refilter } = setup()
  await user.click(screen.getByRole('button', { name: 'Select imports' }))
  await user.click(screen.getByRole('checkbox', { name: 'Select one' }))
  expect(screen.getByRole('option', { name: '1 item selected' })).toBeInTheDocument()
  refilter({ source: 'github' })
  expect(screen.getByRole('combobox', { name: 'Select imports' })).toBeVisible()
  expect(screen.getByRole('checkbox', { name: 'Select one' })).not.toBeChecked()
})
