import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router'
import { beforeEach, expect, it, vi } from 'vitest'
import type { Schemas } from '@/api/client'
import { queryKeys } from '@/api/hooks'
import type { Project, Workspace } from '@/api/hooks'
import { TooltipProvider } from '@/components/ui/Tooltip'
import { databaseKeys } from '@/features/databases/api'
import { DatabaseScreen } from '@/features/databases/DatabaseScreen'
import type { Database, QueryResult, Row } from '@/features/databases/model/types'
import type { PageOut } from '@/features/pages/api'
import i18n from '@/i18n'
import { Toaster } from '@/lib/toast'
import { EmbeddedView } from './DatabaseViewBlock'

const post = vi.hoisted(() => vi.fn())
vi.mock('@/api/client', async (original) => {
  const actual = await original<typeof import('@/api/client')>()
  return { ...actual, api: { ...actual.api, POST: post } }
})
vi.mock('@/features/databases/live', () => ({
  useIndexing: () => false,
  useLiveRows: () => {},
}))
vi.mock('@/features/pages/page/PageSections', () => ({ PageSections: () => null }))

const date = '2026-11-24T08:00:00Z'
const workspace = { id: 'workspace', slug: 'workspace', kind: 'personal' } as Workspace
const project = { id: 'project', slug: 'project' } as Project
const rows: Row[] = Array.from({ length: 53 }, (_, index) => ({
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
  public_form_submission: false,
  automation_suggestions: {},
  values: { stage: index < 18 ? 'planned' : 'done' },
}))

function setup(embedded: boolean, layout: 'table' | 'list', all: boolean, grouped = false) {
  const database = {
    id: 'db',
    project_id: project.id,
    title: 'Database',
    role: 'guest',
    schema_version: 1,
    trashed_at: null,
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
        config: { ...(all && { row_limit: null }), ...(grouped && { group_by: 'stage' }) },
        filter_revision: 0,
        has_missing_properties: false,
        created_at: date,
        updated_at: date,
      },
    ],
  } as Database
  const groups = grouped
    ? [
        { key: null, count: 0, hidden: false, relation: null },
        { key: 'planned', count: 18, hidden: false, relation: null },
        { key: 'done', count: 35, hidden: false, relation: null },
      ]
    : null
  post.mockImplementation(async (_path: string, { body }: { body: Schemas['DatabaseQuery'] }) => {
    const start = Number(body.cursor ?? 0)
    const matching = body.group ? rows.filter((row) => row.values.stage === body.group?.key) : rows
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
    return { data, response: { ok: true } }
  })
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  client.setQueryData(queryKeys.me, { user: { id: 'reader', name: 'Reader' } })
  client.setQueryData(databaseKeys.detail(database.id), database)
  return render(
    <MemoryRouter>
      <QueryClientProvider client={client}>
        <Toaster>
          <TooltipProvider>
            {embedded ? (
              <EmbeddedView
                blockId="block"
                databaseId={database.id}
                viewId="view"
                database={database}
                workspace={workspace}
                project={project}
                canEditPage={false}
                editable={false}
                onViewChange={() => {}}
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
    </MemoryRouter>,
  )
}

beforeEach(async () => {
  await i18n.changeLanguage('en')
  post.mockReset()
})

function renderedRows(container: HTMLElement) {
  return Array.from(container.querySelectorAll<HTMLElement>('[data-database-row-id]'))
}

const surfaces = [
  ['full table', false, 'table'],
  ['full list', false, 'list'],
  ['embedded table', true, 'table'],
  ['embedded list', true, 'list'],
] as const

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
  'loads every page automatically in the %s with All',
  async (_name, embedded, layout) => {
    const { container } = setup(embedded, layout, true)
    await screen.findByText('Row 53')
    expect(renderedRows(container)).toHaveLength(53)
    expect(post).toHaveBeenCalledTimes(3)
    expect(screen.queryByRole('button', { name: /Show more/ })).toBeNull()
  },
)

it.each(surfaces)(
  'shares the row limit across groups in the %s',
  async (_name, embedded, layout) => {
    const { container } = setup(embedded, layout, false, true)
    const user = userEvent.setup()
    await screen.findByText('Row 25')
    expect(renderedRows(container)).toHaveLength(25)
    expect(screen.queryByText('No Stage')).toBeNull()
    await user.click(screen.getByRole('button', { name: 'Show more (28 remaining)' }))
    await screen.findByText('Row 50')
    expect(renderedRows(container)).toHaveLength(50)
  },
)
