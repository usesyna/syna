import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor } from '@testing-library/react'
import { beforeEach, expect, it, vi } from 'vitest'
import { TooltipProvider } from '@/components/ui/Tooltip'
import i18n from '@/i18n'
import { DatabaseContext } from '../context'
import type { DatabaseContextValue } from '../context'
import { viewConfig } from '../model/types'
import type { Database, Property, QueryResult, View } from '../model/types'
import { ViewControlsContext } from '../viewContext'
import type { ViewControls } from '../viewContext'
import { BoardView } from './BoardView'

const { post } = vi.hoisted(() => ({ post: vi.fn() }))
vi.mock('@/api/client', async (original) => {
  const actual = await original<typeof import('@/api/client')>()
  return { ...actual, api: { ...actual.api, POST: post } }
})

const date = '2026-11-21T10:00:00Z'
const properties: Property[] = [
  { id: 'title', name: 'Name', type: 'title', config: {}, deleted_at: null },
  {
    id: 'status',
    name: 'Status',
    type: 'select',
    config: { options: [{ id: 'todo', name: 'To do', color: 'gray' }] },
    deleted_at: null,
  },
]
const result: QueryResult = {
  rows: [],
  users: [],
  total: 0,
  next_cursor: null,
  groups: [{ key: 'todo', count: 0, hidden: false, relation: null }],
  chart: null,
  filter_revision: null,
}

function setup({ canEdit, canEditView }: { canEdit: boolean; canEditView: boolean }) {
  post.mockResolvedValue({ data: result, response: { ok: true } })
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const view: View = {
    id: 'view',
    name: 'Board',
    database_id: 'db',
    layout: 'board',
    position: 0,
    filter_revision: 0,
    has_missing_properties: false,
    page_id: 'page',
    config: { group_by: 'status' },
    created_at: date,
    updated_at: date,
  }
  const config = viewConfig(view)
  const spec = { filter: null, sorts: [], group_by: 'status', search: '' }
  const database = { id: 'db', properties } as Database
  const context = {
    database,
    project: { id: 'project' },
    canEdit,
    canEditView,
    propertyById: (id: string) => properties.find((property) => property.id === id),
    cells: { locale: 'en', userName: () => undefined, userIdByName: () => undefined },
    me: { id: 'editor', name: 'Editor' },
    learnUsers: () => {},
    actions: {},
  } as unknown as DatabaseContextValue
  const controls = {
    view,
    spec,
    config,
    saved: config,
    visible: properties,
  } as unknown as ViewControls
  render(
    <QueryClientProvider client={client}>
      <TooltipProvider>
        <DatabaseContext.Provider value={context}>
          <ViewControlsContext.Provider value={controls}>
            <BoardView />
          </ViewControlsContext.Provider>
        </DatabaseContext.Provider>
      </TooltipProvider>
    </QueryClientProvider>,
  )
}

beforeEach(async () => {
  await i18n.changeLanguage('en')
  post.mockReset()
})

it('offers a new card to editors of the database who only read the page', async () => {
  setup({ canEdit: true, canEditView: false })
  expect(await screen.findByRole('button', { name: 'New card in To do' })).toBeInTheDocument()
  expect(screen.queryByRole('button', { name: 'Calculate over the cards' })).toBeNull()
  expect(screen.queryByRole('button', { name: 'Column actions' })).toBeNull()
})

it('keeps rows to editors of the database while editors of the page arrange the view', async () => {
  setup({ canEdit: false, canEditView: true })
  expect(
    await screen.findByRole('button', { name: 'Calculate over the cards' }),
  ).toBeInTheDocument()
  expect(screen.getByRole('button', { name: 'Column actions' })).toBeInTheDocument()
  expect(screen.queryByRole('button', { name: 'New card in To do' })).toBeNull()
})

it('asks for its columns together, and not for the empty ones', async () => {
  const counted = {
    ...result,
    groups: ['todo', 'doing', 'done'].map((key, index) => ({
      key,
      count: index === 2 ? 0 : 1,
      hidden: false,
      relation: null,
    })),
  }
  setup({ canEdit: true, canEditView: true })
  post.mockImplementation((path: string, { body }: { body: { queries?: unknown[] } }) =>
    Promise.resolve({
      data: path.endsWith('/queries') ? body.queries!.map(() => result) : counted,
      response: { ok: true },
    }),
  )
  await waitFor(() => expect(post).toHaveBeenCalledTimes(2))
  await screen.findAllByRole('region')
  expect(post.mock.calls.map(([path]) => (path as string).split('/').at(-1))).toEqual([
    'query',
    'queries',
  ])
  const [, { body }] = post.mock.calls[1] as [string, { body: { queries: { group: unknown }[] } }]
  expect(body.queries.map((query) => query.group)).toEqual([{ key: 'todo' }, { key: 'doing' }])
})
