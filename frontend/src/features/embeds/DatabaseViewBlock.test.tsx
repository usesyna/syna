import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import type { Schemas } from '@/api/client'
import { queryKeys } from '@/api/hooks'
import type { Project, Workspace } from '@/api/hooks'
import { TooltipProvider } from '@/components/ui/Tooltip'
import { databaseKeys } from '@/features/databases/api'
import { DatabaseScreen } from '@/features/databases/DatabaseScreen'
import type { Database, QueryResult, Row, View } from '@/features/databases/model/types'
import { encodeAdhoc } from '@/features/databases/model/viewState'
import type { PageOut } from '@/features/pages/api'
import { peopleKeys } from '@/features/people/api'
import i18n from '@/i18n'
import { Toaster } from '@/lib/toast'
import { EmbeddedView } from './DatabaseViewBlock'
import { setBlockUi } from './state'

const { post, patch } = vi.hoisted(() => ({ post: vi.fn(), patch: vi.fn() }))
vi.mock('@/api/client', async (original) => {
  const actual = await original<typeof import('@/api/client')>()
  return { ...actual, api: { ...actual.api, POST: post, PATCH: patch } }
})
vi.mock('@/features/databases/live', () => ({
  useIndexing: () => false,
  useLiveRows: () => {},
}))
vi.mock('@/features/pages/page/PageSections', () => ({ PageSections: () => null }))

const date = '2026-11-24T08:00:00Z'
const project = { id: 'project', slug: 'project' } as Project
const rows: Row[] = Array.from({ length: 76 }, (_, index) => ({
  id: String(index + 1),
  project_id: project.id,
  database_id: 'db',
  title: `Row ${index + 1}`,
  icon: null,
  number: null,
  position: index,
  version: 1,
  level_rank: 10,
  created_at: date,
  updated_at: date,
  trashed_at: null,
  created_by_id: null,
  updated_by_id: null,
  updated_by_agent: null,
  created_by_agent: null,
  public_form_submission: false,
  cover: null,
  automation_suggestions: {},
  colors: null,
  values: { stage: index < 35 ? 'planned' : 'done' },
}))

function setup(
  embedded: boolean,
  layout: 'table' | 'list',
  all: boolean,
  grouped = false,
  {
    failPage = false,
    role = 'guest',
    configure,
    own,
    onViewChange = () => {},
    canEditPage = Boolean(own),
    inPage = false,
    locked = false,
  }: {
    failPage?: boolean
    role?: Database['role']
    configure?: (client: QueryClient, database: Database, workspace: Workspace) => void
    /** The block shows a view of its own, in a page its reader may edit. */
    own?: View
    onViewChange?: (viewId: string) => void
    canEditPage?: boolean
    /** The database lives in the page that shows it. */
    inPage?: boolean
    locked?: boolean
  } = {},
) {
  const workspace = {
    id: 'workspace',
    slug: 'workspace',
    kind: 'personal',
    role: 'owner',
    role_needed: { export: 'guest' },
  } as Partial<Workspace> as Workspace
  const database: Database = {
    id: 'db',
    project_id: project.id,
    workspace_id: workspace.id,
    parent_id: inPage ? 'page' : null,
    title: 'Database',
    description: '',
    icon: null,
    breadcrumbs: [],
    full_width: false,
    level_rank: 10,
    role,
    schema_version: 1,
    restricted_by: null,
    restricted_to: null,
    created_at: date,
    updated_at: date,
    trashed_at: null,
    templates: [],
    deleted_properties: [],
    task_settings: { assigned_property: null, done_property: null, done_option: null },
    page_layout: 'stacked',
    page_layout_set: false,
    page_layout_default: { value: 'stacked', source: 'instance' },
    properties: [
      { id: 'title', name: 'Name', type: 'title', config: {}, deleted_at: null },
      {
        id: 'stage',
        name: 'Stage',
        type: 'select',
        config: {
          options: [
            { id: 'planned', name: 'Planned' },
            { id: 'done', name: 'Done' },
          ],
        },
        deleted_at: null,
      },
    ],
    views: [
      {
        id: 'view',
        name: 'Items',
        layout,
        database_id: 'db',
        position: 0,
        config: {
          ...(all && { row_limit: null }),
          ...(grouped && { group_by: 'stage' }),
          ...(locked && { locked }),
        },
        filter_revision: 0,
        has_missing_properties: false,
        page_id: null,
        created_at: date,
        updated_at: date,
      },
    ],
  }
  const groups = grouped
    ? [
        { key: null, count: 0, hidden: false, relation: null },
        { key: 'planned', count: 35, hidden: false, relation: null },
        { key: 'done', count: 41, hidden: false, relation: null },
      ]
    : null
  let shouldFail = failPage
  const answer = (body: Schemas['DatabaseQuery']) => {
    const start = Number(body.cursor ?? 0)
    if (start > 0 && shouldFail) {
      shouldFail = false
      throw new Error('Next page failed')
    }
    const matching = body.group
      ? rows.filter((row) => row.values.stage === body.group?.key)
      : rows.slice(0, grouped ? 76 : 53)
    // Use smaller server pages to exercise cursor paging even for the All option.
    const end = start + Math.min(body.limit ?? 50, 25)
    const data: QueryResult = {
      rows: matching.slice(start, end),
      total: matching.length,
      next_cursor: end < matching.length ? String(end) : null,
      groups,
      users: [],
      chart: null,
      filter_revision: 0,
    }
    return data
  }
  post.mockImplementation(
    async (
      path: string,
      { body }: { body: Schemas['DatabaseQuery'] & Schemas['DatabaseQueries'] },
    ) => ({
      data: path.endsWith('/queries') ? body.queries.map(answer) : answer(body),
      response: { ok: true },
    }),
  )
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  configure?.(client, database, workspace)
  client.setQueryData(queryKeys.me, { user: { id: 'reader', name: 'Reader' } })
  client.setQueryData(databaseKeys.detail(database.id), database)
  return render(
    <div data-page-test-scroller="" style={{ overflowY: 'auto' }}>
      <MemoryRouter>
        <QueryClientProvider client={client}>
          <Toaster>
            <TooltipProvider>
              {embedded ? (
                <EmbeddedView
                  blockId={own ? 'own-block' : 'block'}
                  databaseId={database.id}
                  viewId={own?.id ?? 'view'}
                  pageId="page"
                  ownView={own}
                  database={database}
                  workspace={workspace}
                  project={project}
                  canEditPage={canEditPage}
                  editable={canEditPage}
                  onViewChange={onViewChange}
                  onRemove={() => {}}
                />
              ) : (
                <DatabaseScreen
                  workspace={workspace}
                  project={project}
                  page={database as unknown as PageOut}
                />
              )}
            </TooltipProvider>
          </Toaster>
        </QueryClientProvider>
      </MemoryRouter>
    </div>,
  )
}

beforeEach(async () => {
  await i18n.changeLanguage('en')
  post.mockReset()
  patch.mockReset()
  const clientHeight = Object.getOwnPropertyDescriptor(Element.prototype, 'clientHeight')!.get!
  vi.spyOn(Element.prototype, 'clientHeight', 'get').mockImplementation(function (this: Element) {
    if (
      this.matches('[data-embed-scroller], [data-database-scroller], [data-page-test-scroller]')
    ) {
      return 3_400
    }
    return clientHeight.call(this)
  })
})

afterEach(() => {
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
})

function renderedRows(container: HTMLElement) {
  return Array.from(container.querySelectorAll<HTMLElement>('[data-database-row-id]'))
}

function watchIntersections(rootMargin: string) {
  const intersect = new Map<Element, () => void>()
  vi.stubGlobal(
    'IntersectionObserver',
    class {
      private target?: Element
      constructor(
        private callback: IntersectionObserverCallback,
        private options?: IntersectionObserverInit,
      ) {}
      observe(target: Element) {
        if (this.options?.rootMargin !== rootMargin) return
        this.target = target
        intersect.set(target, () =>
          this.callback(
            [{ isIntersecting: true, target } as IntersectionObserverEntry],
            this as unknown as IntersectionObserver,
          ),
        )
      }
      disconnect() {
        if (this.target) intersect.delete(this.target)
      }
    },
  )
  return intersect
}

const surfaces = [
  ['full table', false, 'table'],
  ['full list', false, 'list'],
  ['embedded table', true, 'table'],
  ['embedded list', true, 'list'],
] as const

it.each(['Andrea Rossi', 'Rossi, Andrea'])(
  'skips the ambiguous pasted name %s in an embedded table',
  async (name) => {
    const { container } = setup(true, 'table', false, false, {
      configure: (client, database, workspace) => {
        workspace.kind = 'company'
        database.role = 'editor'
        database.templates = []
        database.properties.push({
          id: 'owner',
          name: 'Owner',
          type: 'person',
          config: {},
          deleted_at: null,
        })
        client.setQueryData(peopleKeys.members(workspace.id), [
          { user_id: 'first', name },
          { user_id: 'second', name },
          { user_id: 'third', name: 'Rossi' },
          { user_id: 'fourth', name: 'Andrea' },
        ])
      },
    })
    await screen.findByText('Row 1')
    fireEvent.mouseDown(container.querySelector('[data-cell][data-row="0"][data-col="2"]')!)
    fireEvent.paste(screen.getByRole('grid'), {
      clipboardData: { getData: (type: string) => (type === 'text/plain' ? name : '') },
    })
    expect(await screen.findByText('1 cell skipped')).toBeVisible()
    expect(post.mock.calls.every(([path]) => path.endsWith('/query'))).toBe(true)
  },
)

it('heads a view of the database with its title, and names the view beside it, without tabs', async () => {
  setup(true, 'list', false, false, { role: 'editor', canEditPage: true })
  expect(screen.getByRole('region', { name: 'Database' })).toBeVisible()
  expect(screen.getByRole('link', { name: 'Database' })).toBeVisible()
  expect(screen.getByRole('link', { name: 'Open Database as a full page' })).toBeVisible()
  expect(screen.getByText('Items')).toBeVisible()
  expect(screen.queryByRole('tab')).toBeNull()
  // A view of the database is renamed on the database's page.
  expect(screen.queryByRole('textbox', { name: 'View name' })).toBeNull()
})

it('keeps the changes of an editor of the database who only reads the page to themselves', async () => {
  // A sort changed from the block, kept for this reader.
  setBlockUi('block', {
    adhoc: encodeAdhoc({ sorts: [{ property: 'stage', direction: 'ascending' }] }) ?? '',
  })
  setup(true, 'table', false, false, { role: 'editor', canEditPage: false })
  await screen.findByText('Row 1')
  expect(screen.getAllByRole('status').some((bar) => bar.textContent?.includes('Stage'))).toBe(true)
  // Never offered to everyone, nor any other setting of the view.
  expect(screen.queryByRole('button', { name: 'Save for everyone' })).toBeNull()
  expect(screen.queryByRole('textbox', { name: 'View name' })).toBeNull()
  expect(screen.queryByRole('separator', { name: 'Resize Stage' })).toBeNull()
  expect(screen.queryByRole('button', { name: 'Lock view' })).toBeNull()
  expect(patch).not.toHaveBeenCalled()
  setBlockUi('block', { adhoc: '' })
})

it('keeps the tabs of a database that lives in the page', () => {
  setup(true, 'list', false, false, { role: 'editor', canEditPage: true, inPage: true })
  expect(screen.getByRole('tab', { name: 'Items' })).toBeVisible()
})

it('lets a locked view be sorted for oneself, but not saved or set up', async () => {
  setBlockUi('block', {
    adhoc: encodeAdhoc({ sorts: [{ property: 'stage', direction: 'ascending' }] }) ?? '',
  })
  setup(true, 'table', false, false, { role: 'editor', canEditPage: true, locked: true })
  await screen.findByText('Row 1')
  expect(screen.getAllByRole('status').some((bar) => bar.textContent?.includes('Stage'))).toBe(true)
  expect(screen.getByRole('button', { name: /^Filter/ })).toBeVisible()
  expect(screen.queryByRole('button', { name: 'Save for everyone' })).toBeNull()
  expect(screen.queryByRole('button', { name: 'View settings' })).toBeNull()
  patch.mockResolvedValue({ data: { ...ownView, id: 'view' }, response: { ok: true } })
  await userEvent.setup().click(screen.getByRole('button', { name: 'Unlock view' }))
  expect(patch).toHaveBeenCalledExactlyOnceWith('/api/v1/database-views/{view_id}', {
    params: { path: { view_id: 'view' } },
    body: { config: { locked: false } },
  })
  setBlockUi('block', { adhoc: '' })
})

const ownView: View = {
  id: 'own',
  name: 'This page',
  layout: 'list',
  database_id: 'db',
  position: 0,
  config: {},
  filter_revision: 0,
  has_missing_properties: false,
  page_id: 'page',
  created_at: date,
  updated_at: date,
}

it('shows the own view of the block alone and lets the editors of the page change it', async () => {
  const onViewChange = vi.fn()
  setup(true, 'list', false, false, { own: ownView, onViewChange, inPage: true })
  patch.mockResolvedValue({ data: { ...ownView, name: 'Mine' }, response: { ok: true } })
  // Its name heads the block, and it is the only tab: the database's views stay apart.
  const heading = screen.getByRole('textbox', { name: 'View name' })
  expect(heading).toHaveValue('This page')
  expect(screen.getAllByRole('tab').map((tab) => tab.textContent)).toEqual(['This page'])
  const user = userEvent.setup()
  await user.clear(heading)
  await user.type(heading, 'Mine{Enter}')
  // Saved to the block's own view, although the reader cannot change the database's views.
  expect(patch).toHaveBeenCalledExactlyOnceWith('/api/v1/database-views/{view_id}', {
    params: { path: { view_id: 'own' } },
    body: { name: 'Mine' },
  })
  expect(screen.queryByText(/same view as on the database's page/)).toBeNull()

  await user.click(screen.getByRole('tab', { name: 'This page' }))
  await user.click(await screen.findByRole('menuitem', { name: "Use the database's views" }))
  expect(onViewChange).toHaveBeenCalledExactlyOnceWith('view')
})

it('lets the editors of the page arrange its own view, and only them', async () => {
  const table = { ...ownView, layout: 'table' as const }
  // An editor of the page who only reads the database: the view's settings, not the database's.
  const { unmount } = setup(true, 'table', false, false, { own: table, role: 'viewer' })
  await screen.findByText('Row 1')
  expect(screen.getByRole('separator', { name: 'Resize Stage' })).toBeInTheDocument()
  const user = userEvent.setup()
  await user.click(screen.getByRole('button', { name: 'View settings' }))
  expect(await screen.findByText('Rows shown')).toBeInTheDocument()
  expect(screen.queryByText('My tasks settings')).toBeNull()
  unmount()

  // An editor of the database who only reads the page changes neither.
  setup(true, 'table', false, false, { own: table, role: 'editor', canEditPage: false })
  await screen.findByText('Row 1')
  expect(screen.queryByRole('separator', { name: 'Resize Stage' })).toBeNull()
  expect(screen.queryByRole('button', { name: 'View settings' })).toBeNull()
})

it('makes a view of the block alone from a view of the database', async () => {
  const onViewChange = vi.fn()
  setup(true, 'list', false, false, { onViewChange, canEditPage: true, inPage: true })
  const query = post.getMockImplementation()!
  post.mockImplementation((path: string, init: never) =>
    path === '/api/v1/databases/{database_id}/views'
      ? Promise.resolve({ data: { ...ownView, id: 'new' }, response: { ok: true } })
      : query(path, init),
  )
  const user = userEvent.setup()
  // The reader cannot add views to the database, only one for this page.
  await user.click(screen.getByRole('button', { name: 'Add a view' }))
  expect(screen.queryByRole('button', { name: 'Table' })).toBeNull()
  await user.click(screen.getByRole('button', { name: 'A view for this page only' }))
  await waitFor(() => expect(onViewChange).toHaveBeenCalledExactlyOnceWith('new'))
  expect(post).toHaveBeenCalledWith('/api/v1/databases/{database_id}/views', {
    params: { path: { database_id: 'db' } },
    // Started from the view shown as it is saved: no settings sent back as new ones.
    body: { name: 'Items', layout: 'list', config: {}, page_id: 'page', source_view_id: 'view' },
  })
})

it('goes from a chosen view of the database to one of the page and back, without tabs', async () => {
  const onViewChange = vi.fn()
  const editor = { onViewChange, canEditPage: true }
  const { unmount } = setup(true, 'list', false, false, editor)
  const query = post.getMockImplementation()!
  post.mockImplementation((path: string, init: never) =>
    path === '/api/v1/databases/{database_id}/views'
      ? Promise.resolve({ data: { ...ownView, id: 'new' }, response: { ok: true } })
      : query(path, init),
  )
  const user = userEvent.setup()
  expect(screen.queryByRole('tab')).toBeNull()
  await user.click(screen.getByRole('button', { name: 'A view for this page only' }))
  await waitFor(() => expect(onViewChange).toHaveBeenCalledExactlyOnceWith('new'))
  unmount()

  onViewChange.mockClear()
  setup(true, 'list', false, false, { ...editor, own: ownView })
  expect(screen.queryByRole('tab')).toBeNull()
  await user.click(screen.getByRole('button', { name: "Use the database's views" }))
  expect(onViewChange).toHaveBeenCalledExactlyOnceWith('view')
})

it.each(surfaces)('shows 25 rows at a time in the %s', async (_name, embedded, layout) => {
  const { container } = setup(embedded, layout, false)
  const user = userEvent.setup()
  const showMore = await screen.findByRole('button', { name: 'Show more (28 remaining)' })
  expect(renderedRows(container)).toHaveLength(25)
  expect(post).toHaveBeenCalledTimes(1)
  if (embedded) {
    expect(container.querySelector('[data-embed-scroller]')).not.toHaveClass('max-h-[30rem]')
    if (layout === 'table') {
      expect(container.querySelector('[data-database-table-scroller]')).toHaveClass(
        'overflow-x-auto',
      )
    }
  }
  showMore.focus()
  await user.keyboard('{Enter}')
  const lastPage = await screen.findByRole('button', { name: 'Show more (3 remaining)' })
  expect(renderedRows(container)).toHaveLength(50)
  if (layout === 'table') {
    expect(screen.getByRole('grid')).toHaveFocus()
    expect(
      container.querySelector('[data-cursor]')?.closest('[data-database-row-id]'),
    ).toHaveAttribute('data-database-row-id', '26')
  } else {
    expect(renderedRows(container)[25]).toHaveFocus()
  }
  lastPage.focus()
  await user.keyboard('{Enter}')
  await screen.findByText('Row 53')
  expect(renderedRows(container)).toHaveLength(53)
  expect(screen.queryByRole('button', { name: /Show more/ })).toBeNull()
  expect(layout === 'table' ? screen.getByRole('grid') : renderedRows(container)[50]).toHaveFocus()
})

it.each(surfaces)(
  'loads another page only when its sentinel is reached in the %s with All',
  async (_name, embedded, layout) => {
    const intersect = watchIntersections('0px')
    const { container } = setup(embedded, layout, true)
    await screen.findByText('Row 25')
    await waitFor(() => expect(intersect.size).toBe(1))
    expect(post).toHaveBeenCalledTimes(1)
    expect(screen.queryByText('Row 26')).toBeNull()
    if (embedded) {
      expect(container.querySelector('[data-embed-scroller]')).toHaveClass(
        'max-h-[30rem]',
        'overflow-auto',
      )
    }

    act(() => intersect.values().next().value?.())
    await screen.findByText('Row 50')
    expect(post).toHaveBeenCalledTimes(2)
    expect(screen.queryByText('Row 51')).toBeNull()
    expect(screen.queryByRole('button', { name: /Show more/ })).toBeNull()
  },
)

it.each(surfaces)(
  'applies and expands the limit independently in each group in the %s',
  async (_name, embedded, layout) => {
    const { container } = setup(embedded, layout, false, true)
    const user = userEvent.setup()
    await screen.findByText('Row 60')
    expect(renderedRows(container)).toHaveLength(25 + 25)
    expect(screen.queryByText('No Stage')).toBeNull()
    expect(screen.queryByText('Row 26')).toBeNull()
    expect(screen.queryByText('Row 61')).toBeNull()

    await user.click(screen.getByRole('button', { name: 'Show more (10 remaining)' }))
    await screen.findByText('Row 35')
    expect(screen.getByRole('button', { name: 'Show more (16 remaining)' })).toBeEnabled()
    expect(renderedRows(container)).toHaveLength(35 + 25)
    expect(screen.queryByText('Row 61')).toBeNull()

    await user.click(screen.getByRole('button', { name: 'Show more (16 remaining)' }))
    await screen.findByText('Row 76')
    expect(renderedRows(container)).toHaveLength(76)
    expect(screen.queryByRole('button', { name: /Show more/ })).toBeNull()
  },
)

it.each(['table', 'list'] as const)(
  'loads only the groups reached in an embedded %s with All and pages within a group',
  async (layout) => {
    const intersect = watchIntersections('300px 0px')
    setup(true, layout, true, true)
    await screen.findByText('Planned')
    await waitFor(() => expect(intersect.size).toBe(2))
    expect(post).toHaveBeenCalledTimes(1)

    const planned = Array.from(intersect.entries()).find(([element]) =>
      element.textContent?.includes('Planned'),
    )
    act(() => planned?.[1]())
    await screen.findByText('Row 25')
    expect(post).toHaveBeenCalledTimes(2)
    expect(screen.queryByText('Row 36')).toBeNull()

    await userEvent.setup().click(screen.getByRole('button', { name: 'Load 10 more' }))
    await screen.findByText('Row 35')
    expect(post).toHaveBeenCalledTimes(3)
    expect(screen.queryByText('Row 36')).toBeNull()
  },
)

it.each(['table', 'list'] as const)(
  'retries a failed Show more in an embedded %s without leaving the button busy',
  async (layout) => {
    setup(true, layout, false, false, { failPage: true })
    const user = userEvent.setup()
    await user.click(await screen.findByRole('button', { name: 'Show more (28 remaining)' }))
    const retry = await screen.findByRole('button', { name: 'Retry loading rows' })
    expect(retry).not.toHaveAttribute('aria-busy')
    expect(retry).toHaveFocus()
    expect(screen.queryByRole('button', { name: /Show more/ })).toBeNull()

    await user.click(retry)
    await screen.findByText('Row 50')
    expect(screen.getByRole('button', { name: 'Show more (3 remaining)' })).not.toHaveAttribute(
      'aria-busy',
    )
    expect(screen.queryByRole('button', { name: 'Retry loading rows' })).toBeNull()
  },
)
