import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import type { InfiniteData } from '@tanstack/react-query'
import { act, fireEvent, render, renderHook, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import type { ReactNode } from 'react'
import { MemoryRouter } from 'react-router'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { queryKeys } from '@/api/hooks'
import type { Workspace } from '@/api/hooks'
import type { Schemas } from '@/api/client'
import { useRealtime } from '@/api/RealtimeProvider'
import { TooltipProvider } from '@/components/ui/Tooltip'
import i18n from '@/i18n'
import { Toaster } from '@/lib/toast'
import { pageKeys } from '@/features/pages/api'
import type { PageNode, PageOut } from '@/features/pages/api'
import { deferred } from '@/test-utils'
import { DatabaseContext } from '../context'
import type { DatabaseContextValue } from '../context'
import { databaseKeys, useRows } from '../api'
import type { Database, Property, QueryResult, RowDetail } from '../model/types'
import { useDatabaseActions } from '../useDatabaseActions'
import { RowSurface } from './RowSurface'

const patch = vi.fn()
const get = vi.fn()
const post = vi.fn()
vi.mock('@/api/client', async (original) => {
  const actual = await original<typeof import('@/api/client')>()
  return {
    ...actual,
    api: {
      ...actual.api,
      GET: (...args: unknown[]) =>
        get(...args) ?? (actual.api.GET as (...params: unknown[]) => unknown)(...args),
      PATCH: (...args: unknown[]) => patch(...args),
      POST: (...args: unknown[]) => post(...args),
    },
  }
})
vi.mock('@/features/pages/editor/CollaborativeEditor', () => ({
  default: () => <div>editor</div>,
}))
vi.mock('@/api/RealtimeProvider', () => ({ useRealtime: vi.fn() }))
vi.mock('../automation/RowAutomationHistory', () => ({ RowAutomationHistory: () => null }))

const NOW = '2026-11-20T10:00:00Z'
const workspace = { id: 'w1', slug: 'acme', name: 'Acme', kind: 'team', role: 'editor' }
const project = { id: 'p1', slug: 'general', name: 'Handbook', is_default: false }
const database = {
  id: 'db1',
  project_id: 'p1',
  workspace_id: 'w1',
  properties: [{ id: 'done', name: 'Done', type: 'checkbox', config: {}, deleted_at: null }],
} as Database
const initialRow: RowDetail = {
  id: 'row1',
  database_id: 'db1',
  project_id: 'p1',
  title: 'Fix login',
  icon: null,
  number: null,
  level_rank: 0,
  version: 1,
  position: 1,
  created_at: NOW,
  created_by_id: null,
  updated_at: NOW,
  updated_by_id: null,
  updated_by_agent: null,
  created_by_agent: null,
  trashed_at: null,
  public_form_submission: false,
  cover: null,
  automation_suggestions: {},
  colors: null,
  values: { done: false },
  role: 'editor',
  users: [],
  history_revision: 'before',
  moves: null,
  has_changes: false,
}

const spec = { filter: null, sorts: [], group_by: null, search: '' }
const listKey = databaseKeys.query('db1', spec, undefined, 100)

function rowPageOf(rows: RowDetail[], next_cursor: string | null = null): QueryResult {
  return {
    rows,
    next_cursor,
    users: [],
    total: rows.length,
    groups: null,
    chart: null,
    filter_revision: null,
  }
}

function mountRows(client: QueryClient, first: QueryResult) {
  client.setQueryData<InfiniteData<QueryResult>>(listKey, { pages: [first], pageParams: [null] })
  return renderHook(() => useRows('db1', spec), {
    wrapper: ({ children }: { children: ReactNode }) => (
      <QueryClientProvider client={client}>{children}</QueryClientProvider>
    ),
  })
}

function saved(
  row: RowDetail,
  previous: RowDetail,
  property = 'done',
): Schemas['SpreadsheetResult'] {
  return {
    updated: [
      {
        row,
        previous,
        previous_values: { [property]: previous.values[property] },
        previous_history_revision: previous.history_revision,
        previous_placement: null,
      },
    ],
    skipped: [],
    created: [],
  }
}

function ok<T>(data: T) {
  return { data, response: { ok: true } }
}

const rowPage = (over: Partial<PageOut> = {}) =>
  ({
    id: 'row1',
    project_id: 'p1',
    kind: 'row',
    title: 'Fix login',
    icon: null,
    role: 'editor',
    level_rank: 0,
    trashed_at: null,
    show_subpages: true,
    show_backlinks: false,
    display_defaults: {
      full_width: { value: true, source: 'workspace' },
      show_subpages: { value: true, source: 'project' },
      show_backlinks: { value: false, source: 'workspace' },
    },
    display_overrides: { full_width: null, show_subpages: null, show_backlinks: null },
    ...over,
  }) as PageOut

const child = (over: Partial<PageNode> = {}): PageNode => ({
  private: false,
  node: 'page',
  id: 'sub',
  project_id: 'p1',
  parent_id: 'row1',
  kind: 'doc',
  title: 'Repro steps',
  icon: null,
  level_rank: 0,
  has_children: false,
  updated_at: NOW,
  ...over,
})

function setup(
  page: PageOut,
  children?: PageNode[],
  options: {
    mode?: 'side' | 'center'
    onStep?: (direction: -1 | 1) => void
    onClose?: () => void
    properties?: Property[]
  } = {},
) {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false, staleTime: Infinity } },
  })
  client.setQueryData(queryKeys.me, {
    user: { id: 'u1', name: 'Ann' },
    workspaces: [workspace],
  })
  client.setQueryData(queryKeys.projects('w1'), [project])
  client.setQueryData(pageKeys.page('row1'), page)
  client.setQueryData(databaseKeys.row('row1'), initialRow)
  if (children) client.setQueryData(pageKeys.children('p1', 'row1'), children)
  const rendered = render(
    <QueryClientProvider client={client}>
      <MemoryRouter>
        <TooltipProvider>
          <Toaster>
            <Preview {...options} />
          </Toaster>
        </TooltipProvider>
      </MemoryRouter>
    </QueryClientProvider>,
  )
  return { ...rendered, client }
}

function Preview({
  mode = 'side',
  onStep = () => undefined,
  onClose = () => undefined,
  properties,
}: {
  mode?: 'side' | 'center'
  onStep?: (direction: -1 | 1) => void
  onClose?: () => void
  properties?: Property[]
}) {
  const current = properties
    ? { ...database, properties: [...database.properties, ...properties] }
    : database
  const actions = useDatabaseActions(current)
  const context = {
    workspace: workspace as unknown as Workspace,
    project,
    database: current,
    openRow: vi.fn(),
    actions,
    cells: { locale: 'en', userName: () => undefined },
    propertyById: (id: string) => current.properties.find((prop) => prop.id === id),
  } as unknown as DatabaseContextValue
  return (
    <DatabaseContext.Provider value={context}>
      <RowSurface
        userId="u1"
        mode={mode}
        rowId="row1"
        position={{ index: 0, count: 2, previous: undefined, next: 'row2' }}
        onStep={onStep}
        onClose={onClose}
      />
    </DatabaseContext.Provider>
  )
}

beforeEach(async () => {
  await i18n.changeLanguage('en')
  patch.mockReset()
  get.mockReset()
  post.mockReset()
  vi.mocked(useRealtime).mockClear()
})

it('refreshes the peek and open row lists on a remote page rename', async () => {
  const title = 'Fix sign-in'
  const renamed = { ...initialRow, title }
  get.mockImplementation((path: string) => {
    if (path === '/api/v1/pages/{page_id}') return Promise.resolve(ok(rowPage({ title })))
    if (path === '/api/v1/database-rows/{row_id}') return Promise.resolve(ok(renamed))
  })
  post.mockResolvedValue(ok(rowPageOf([renamed])))
  const { client } = setup(rowPage(), [])
  const rows = mountRows(client, rowPageOf([initialRow]))
  const input = await screen.findByRole('textbox', { name: 'Title' })
  expect(input).toHaveValue(initialRow.title)
  const handleRename = vi
    .mocked(useRealtime)
    .mock.calls.find(([type]) => type === 'page.renamed')![1]
  const event = { database_id: 'db1', row_id: 'other-row' }
  const frame = { type: 'page.renamed', seq: 1, at: NOW, workspace_id: 'w1', data: event }
  act(() => handleRename(event, frame))
  expect(post).not.toHaveBeenCalled()
  const changed = { ...event, row_id: 'row1' }
  act(() => handleRename(changed, { ...frame, data: changed }))
  await waitFor(() => {
    expect(input).toHaveValue(title)
    expect(rows.result.current.data?.pages[0]?.rows[0]?.title).toBe(title)
  })
})

it('lets an editor pick a cover for the page of the row', async () => {
  const user = userEvent.setup()
  const cover = { kind: 'token', attachment_id: null, token: 'pine', offset: 50 } as const
  patch.mockResolvedValue(ok(rowPage({ cover })))
  setup(rowPage({ cover: null }), [])
  await user.click(await screen.findByRole('button', { name: 'Add cover' }))
  await user.click(await screen.findByRole('button', { name: 'Pine' }))
  await waitFor(() =>
    expect(patch).toHaveBeenCalledWith('/api/v1/pages/{page_id}', {
      params: { path: { page_id: 'row1' } },
      body: { cover: { token: 'pine' } },
    }),
  )
})

it('says in Italian why a cover was refused, not the words of the server', async () => {
  await i18n.changeLanguage('it')
  const user = userEvent.setup()
  patch.mockResolvedValue({
    error: {
      code: 'page.cover_unsupported',
      detail: 'Only a doc page or a database row has a cover',
      params: {},
    },
    response: { ok: false, status: 409, headers: new Headers() },
  })
  setup(rowPage({ cover: null }), [])
  await user.click(await screen.findByRole('button', { name: 'Aggiungi copertina' }))
  await user.click(await screen.findByRole('button', { name: 'Pino' }))
  expect(
    await screen.findByText(
      'Solo i documenti e le righe dei database possono avere una copertina.',
    ),
  ).toBeInTheDocument()
  expect(screen.queryByText(/Only a doc page/)).toBeNull()
})

it('keeps an unfinished local rename visible in the row lists', async () => {
  const write = deferred<ReturnType<typeof ok<PageOut>>>()
  const title = 'Fix account access'
  patch.mockReturnValue(write.promise)
  get.mockImplementation((path: string) => {
    if (path === '/api/v1/pages/{page_id}') return Promise.resolve(ok(rowPage({ title })))
    if (path === '/api/v1/database-rows/{row_id}')
      return Promise.resolve(ok({ ...initialRow, title }))
  })
  const { client } = setup(rowPage(), [])
  const input = await screen.findByRole('textbox', { name: 'Title' })
  client.setQueryData<InfiniteData<QueryResult>>(listKey, {
    pages: [rowPageOf([initialRow])],
    pageParams: [null],
  })
  fireEvent.focus(input)
  fireEvent.change(input, { target: { value: title } })
  fireEvent.blur(input)
  await waitFor(() => {
    expect(patch).toHaveBeenCalledOnce()
    expect(client.getQueryData<InfiniteData<QueryResult>>(listKey)?.pages[0]?.rows[0]?.title).toBe(
      title,
    )
  })
  await act(async () => write.resolve(ok(rowPage({ title }))))
})

describe('optimistic row properties', () => {
  const field = () => screen.getByRole('button', { name: 'Done' })
  const checkbox = () => within(field()).getByRole('img')

  it('flips immediately, queues the opposite value, and keeps it visible through the first response', async () => {
    const first = deferred<ReturnType<typeof ok<Schemas['SpreadsheetResult']>>>()
    const second = deferred<ReturnType<typeof ok<Schemas['SpreadsheetResult']>>>()
    post.mockReturnValueOnce(first.promise).mockReturnValueOnce(second.promise)
    const { client } = setup(rowPage(), [])
    await screen.findByText('editor')
    const taskKey = ['tasks', 'u1', 'rows', {}, 0]
    client.setQueryData(listKey, {
      pages: [{ rows: [initialRow], total: 1 }],
      pageParams: [null],
    })
    client.setQueryData(taskKey, {
      tasks: [
        {
          id: initialRow.id,
          database_id: 'db1',
          version: 1,
          status: null,
          status_property: 'done',
          previous_status: false,
        },
      ],
    })
    const listRow = () => client.getQueryData<InfiniteData<QueryResult>>(listKey)?.pages[0]?.rows[0]
    const task = () => client.getQueryData<Schemas['TaskFeed']>(taskKey)?.tasks[0]
    expect(checkbox()).toHaveAccessibleName('Not checked')

    fireEvent.click(field())
    expect(await within(field()).findByRole('img', { name: 'Checked' })).toBeVisible()
    expect(post).toHaveBeenCalledTimes(1)
    expect(listRow()?.values.done).toBe(true)
    expect(task()?.previous_status).toBe(true)
    fireEvent.click(field())
    expect(await within(field()).findByRole('img', { name: 'Not checked' })).toBeVisible()
    expect(post).toHaveBeenCalledTimes(1)

    const checked = {
      ...initialRow,
      version: 2,
      values: { done: true },
      history_revision: 'checked',
    }
    await act(async () => first.resolve(ok(saved(checked, initialRow))))
    await waitFor(() => expect(post).toHaveBeenCalledTimes(2))
    expect(post.mock.calls.map(([, options]) => options.body.cells[0])).toMatchObject([
      { expected_version: 1, expected_value: false, value: true },
      { expected_version: 2, expected_value: true, value: false },
    ])
    expect(checkbox()).toHaveAccessibleName('Not checked')
    expect(listRow()).toMatchObject({ version: 2, values: { done: false } })
    expect(task()).toMatchObject({ version: 2, previous_status: false })
    const unchecked = { ...initialRow, version: 3, history_revision: 'unchecked' }
    await act(async () => second.resolve(ok(saved(unchecked, checked))))
    expect(client.getQueryData(databaseKeys.row('row1'))).toEqual(unchecked)
  })

  it('keeps the first populated live date in My Tasks when another cell is edited', async () => {
    const due = '2026-12-01'
    const row = {
      ...initialRow,
      values: { done: false, removed: { start: '2026-11-01' }, followup: { start: due } },
    }
    const write = deferred<ReturnType<typeof ok<Schemas['SpreadsheetResult']>>>()
    post.mockReturnValueOnce(write.promise)
    const { client } = setup(rowPage(), [], {
      properties: ['removed', 'empty', 'followup'].map((id) => ({
        id,
        name: id,
        type: 'date',
        config: {},
        deleted_at: id === 'removed' ? NOW : null,
      })),
    })
    await act(async () => {
      client.setQueryData(databaseKeys.row(row.id), row)
    })
    const taskKey = ['tasks', 'u1', 'rows', {}, 0]
    client.setQueryData(taskKey, {
      tasks: [{ id: row.id, database_id: row.database_id, version: 1, due }],
    })
    await screen.findByText('editor')
    fireEvent.click(field())
    const task = () => client.getQueryData<Schemas['TaskFeed']>(taskKey)?.tasks[0]
    await waitFor(() => expect(post).toHaveBeenCalledOnce())
    expect(task()?.due).toBe(due)
    const updated = { ...row, version: 2, values: { ...row.values, done: true } }
    await act(async () => write.resolve(ok(saved(updated, row))))
    expect(task()).toMatchObject({ version: 2, due })
  })

  it('keeps pagination running and preserves an edit made while fetching the next page', async () => {
    const write = deferred<ReturnType<typeof ok<Schemas['SpreadsheetResult']>>>()
    const nextPage = deferred<ReturnType<typeof ok<QueryResult>>>()
    const checked = { ...initialRow, version: 2, values: { done: true } }
    const nextRow = { ...initialRow, id: 'row2', title: 'Fix logout' }
    const first = rowPageOf([initialRow], 'next')
    const second = rowPageOf([nextRow])
    let pagingSignal: AbortSignal | undefined
    post.mockImplementation((path: string, { body, signal }) => {
      if (path.endsWith('/spreadsheet')) return write.promise
      if (body.cursor === 'next' && !pagingSignal) {
        pagingSignal = signal
        return nextPage.promise
      }
      return Promise.resolve(ok(body.cursor === 'next' ? second : rowPageOf([checked], 'next')))
    })
    const { client } = setup(rowPage(), [])
    const rows = mountRows(client, first)
    await screen.findByText('editor')
    let fetch!: ReturnType<typeof rows.result.current.fetchNextPage>
    act(() => {
      fetch = rows.result.current.fetchNextPage({ cancelRefetch: false })
    })
    await waitFor(() => expect(pagingSignal).toBeDefined())
    fireEvent.click(field())
    expect(pagingSignal?.aborted).toBe(false)

    await act(async () => write.resolve(ok(saved(checked, initialRow))))
    expect(pagingSignal?.aborted).toBe(false)
    await act(async () => {
      nextPage.resolve(ok(second))
      const result = await fetch
      expect(result.isError).toBe(false)
      expect(result.data?.pages.map((page) => page.rows[0])).toEqual([checked, nextRow])
    })
    await waitFor(() =>
      expect(post.mock.calls.filter(([path]) => path.endsWith('/query'))).toHaveLength(3),
    )
  })

  it.each([
    {
      type: 'multi_select',
      config: {
        options: [
          { id: 'urgent', name: 'Urgent', color: 'red' },
          { id: 'internal', name: 'Internal', color: 'blue' },
        ],
      },
      ids: ['urgent', 'internal'],
      labels: ['Urgent', 'Internal'],
    },
    {
      type: 'relation',
      config: { database_id: 'linked-db' },
      ids: ['alpha', 'beta'],
      labels: ['Alpha project', 'Beta project'],
    },
  ] as const)(
    'preserves two quick selections in a $type field',
    async ({ type, config, ids, labels }) => {
      const first = deferred<ReturnType<typeof ok<Schemas['SpreadsheetResult']>>>()
      const second = deferred<ReturnType<typeof ok<Schemas['SpreadsheetResult']>>>()
      const linked = ids.map((id, index) => ({ id, title: labels[index]!, icon: null }))
      const values = type === 'relation' ? linked : ids
      const writes = vi.fn().mockReturnValueOnce(first.promise).mockReturnValueOnce(second.promise)
      post.mockImplementation((path: string, request: unknown) =>
        path.endsWith('/spreadsheet')
          ? writes(request)
          : Promise.resolve(ok(rowPageOf(linked.map((item) => ({ ...initialRow, ...item }))))),
      )
      const { client } = setup(rowPage(), [], {
        properties: [{ id: 'choices', name: 'Choices', type, config, deleted_at: null }],
      })
      fireEvent.click(await screen.findByRole('button', { name: 'Choices' }))
      const [firstOption, secondOption] = await Promise.all(
        labels.map((name) => screen.findByRole('option', { name })),
      )
      act(() => {
        firstOption!.click()
        secondOption!.click()
      })
      expect(client.getQueryData<RowDetail>(databaseKeys.row('row1'))?.values.choices).toEqual(
        values,
      )
      const one = { ...initialRow, version: 2, values: { choices: [values[0]] } }
      const both = { ...initialRow, version: 3, values: { choices: values } }
      await act(async () => first.resolve(ok(saved(one, initialRow, 'choices'))))
      await waitFor(() => expect(writes).toHaveBeenCalledTimes(2))
      expect(writes.mock.calls.map(([options]) => options.body.cells[0])).toMatchObject([
        { value: [ids[0]] },
        { expected_value: [values[0]], value: ids },
      ])
      await act(async () => second.resolve(ok(saved(both, one, 'choices'))))
      expect(client.getQueryData<RowDetail>(databaseKeys.row('row1'))?.values.choices).toEqual(
        values,
      )
    },
  )

  it.each(['network error', 'conflict'])('rolls back and refetches after a %s', async (failure) => {
    const write = deferred<ReturnType<typeof ok<Schemas['SpreadsheetResult']>>>()
    const server = { ...initialRow, version: 2 }
    get.mockImplementation((path: string) =>
      path === '/api/v1/database-rows/{row_id}' ? Promise.resolve(ok(server)) : undefined,
    )
    post.mockReturnValue(write.promise)
    const { client } = setup(rowPage(), [])
    await screen.findByText('editor')
    fireEvent.click(field())
    expect(await within(field()).findByRole('img', { name: 'Checked' })).toBeVisible()
    await act(async () =>
      write.resolve(
        failure === 'conflict'
          ? ok({ created: [], updated: [], skipped: [0] })
          : {
              data: { created: [], updated: [], skipped: [] },
              response: new Response(null, { status: 503 }),
            },
      ),
    )
    expect(await within(field()).findByRole('img', { name: 'Not checked' })).toBeVisible()
    await waitFor(() => expect(client.getQueryData(databaseKeys.row('row1'))).toEqual(server))
    expect(screen.getByText("The value couldn't be saved")).toBeVisible()
  })
})

afterEach(() => {
  localStorage.clear()
})

describe('the sub-pages of a row peeked beside its view', () => {
  it('lists the sub-pages the reader can open under the text', async () => {
    setup(rowPage(), [child(), child({ id: 'sub2', title: 'Notes' })])
    const section = await screen.findByRole('region', { name: 'Sub-pages2' })
    expect(section).toHaveTextContent('Repro steps')
    expect(screen.getByRole('link', { name: /Notes/ })).toHaveAttribute(
      'href',
      '/w/acme/p/general/pages/sub2',
    )
  })

  it('shows nothing when the row has no sub-pages', async () => {
    setup(rowPage(), [])
    await screen.findByText('editor')
    expect(screen.queryByRole('region', { name: /Sub-pages/ })).toBeNull()
  })

  it('stays hidden when the row is set not to show them', async () => {
    setup(rowPage({ show_subpages: false }), [child()])
    await screen.findByText('editor')
    expect(screen.queryByRole('button', { name: /Sub-pages/ })).toBeNull()
  })

  it('shows where a row setting comes from and lets an editor override and reset it', async () => {
    const initial = rowPage()
    const hidden = rowPage({
      show_subpages: false,
      display_overrides: { ...initial.display_overrides, show_subpages: false },
    })
    patch
      .mockResolvedValueOnce({ data: hidden, response: { ok: true } })
      .mockResolvedValueOnce({ data: initial, response: { ok: true } })
    // The refetch after each change answers with the page as the server stored it.
    get.mockImplementation((path: string) => {
      if (path === '/api/v1/pages/{page_id}/children') {
        return Promise.resolve({ data: [child()], response: { ok: true } })
      }
      if (path !== '/api/v1/pages/{page_id}') return undefined
      const data = patch.mock.calls.length === 1 ? hidden : initial
      return Promise.resolve({ data, response: { ok: true } })
    })
    const user = userEvent.setup()
    setup(initial, [child()])
    const actions = await screen.findByRole('button', { name: 'Row actions' })
    await user.click(actions)
    expect(screen.queryByRole('menuitem', { name: /^Width/ })).not.toBeInTheDocument()
    const subpages = screen.getByRole('menuitem', { name: 'Sub-pages, Default · show' })
    subpages.focus()
    await user.keyboard('{ArrowRight}')
    expect(
      screen.getByRole('menuitemradio', { name: /Default, Show, from the Handbook project/ }),
    ).toHaveAttribute('aria-checked', 'true')
    await user.click(screen.getByRole('menuitemradio', { name: 'Hide' }))
    await waitFor(() => expect(patch).toHaveBeenCalledTimes(1))
    expect(patch.mock.calls[0]?.[1]).toMatchObject({ body: { show_subpages: false } })

    await user.click(actions)
    const override = await screen.findByRole('menuitem', { name: 'Sub-pages, Hide' })
    override.focus()
    await user.keyboard('{ArrowRight}')
    await user.click(screen.getByRole('menuitem', { name: 'Return to default' }))
    await waitFor(() => expect(patch).toHaveBeenCalledTimes(2))
    expect(patch.mock.calls[1]?.[1]).toMatchObject({ body: { show_subpages: null } })
  })

  it('has no display menu for a reader who cannot edit', async () => {
    setup(rowPage({ role: 'viewer' }), [child()])
    await screen.findByRole('region', { name: 'Sub-pages1' })
    expect(screen.queryByRole('button', { name: 'Row actions' })).toBeNull()
  })
})

describe('row opening controls', () => {
  it('traps focus as soon as the centre sheet opens', () => {
    const { getByRole } = render(<button>Outside preview</button>)
    const outside = getByRole('button', { name: 'Outside preview' })
    outside.focus()
    setup(rowPage(), [], { mode: 'center' })
    const dialog = screen.getByRole('dialog', { name: 'Open row' })
    expect(dialog).toHaveFocus()

    outside.focus()
    expect(dialog).toHaveFocus()
  })

  it('keeps the side width per reader after the panel is closed and reopened', async () => {
    const user = userEvent.setup()
    const first = setup(rowPage(), [])
    const panel = screen.getByRole('complementary', { name: 'Open row' })
    expect(panel).toHaveStyle({ width: '520px' })
    const handle = screen.getByRole('separator', { name: 'Row panel width' })
    handle.focus()
    await user.keyboard('{ArrowLeft}')
    expect(panel).toHaveStyle({ width: '544px' })
    first.unmount()

    setup(rowPage(), [])
    expect(screen.getByRole('complementary', { name: 'Open row' })).toHaveStyle({ width: '544px' })
  })

  it('uses arrows in the centre sheet without taking them from the title field', async () => {
    const user = userEvent.setup()
    const onStep = vi.fn()
    const onClose = vi.fn()
    setup(rowPage(), [], { mode: 'center', onStep, onClose })
    const dialog = screen.getByRole('dialog', { name: 'Open row' })
    await screen.findByRole('button', { name: 'Next row' })
    expect(dialog).toHaveTextContent('1 of 2')
    expect(screen.getByRole('button', { name: 'Previous row' })).toBeDisabled()
    await user.click(screen.getByRole('button', { name: 'Next row' }))
    await user.keyboard('{ArrowDown}')
    expect(onStep.mock.calls).toEqual([[1], [1]])

    await user.click(screen.getByRole('textbox', { name: 'Title' }))
    await user.keyboard('{ArrowDown}')
    expect(onStep).toHaveBeenCalledTimes(2)
    await user.keyboard('{Escape}')
    expect(onClose).not.toHaveBeenCalled()
    await user.keyboard('{Escape}')
    expect(onClose).toHaveBeenCalledOnce()
  })
})
