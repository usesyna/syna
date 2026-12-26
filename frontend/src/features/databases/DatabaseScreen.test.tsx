import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import type { ReactNode } from 'react'
import { MemoryRouter } from 'react-router'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { queryKeys } from '@/api/hooks'
import type { Project, Workspace } from '@/api/hooks'
import { TooltipProvider } from '@/components/ui/Tooltip'
import type { PageOut } from '@/features/pages/api'
import i18n from '@/i18n'
import { Toaster } from '@/lib/toast'
import { databaseKeys } from './api'
import { DatabaseScreen } from './DatabaseScreen'
import type { Database } from './model/types'

const { post } = vi.hoisted(() => ({ post: vi.fn() }))
vi.mock('@/api/client', async (original) => {
  const actual = await original<typeof import('@/api/client')>()
  return { ...actual, api: { ...actual.api, POST: post } }
})
vi.mock('./live', () => ({ useIndexing: () => false, useLiveRows: () => {} }))
vi.mock('@/features/pages/page/PageSections', () => ({ PageSections: () => null }))
vi.mock('@/features/shell/WorkspaceContext', async (original) => ({
  ...(await original<typeof import('@/features/shell/WorkspaceContext')>()),
  TopBarSlot: ({ children }: { children: ReactNode }) => children,
}))

const date = '2026-12-01T09:00:00Z'
const workspace = {
  id: 'workspace',
  slug: 'workspace',
  kind: 'personal',
  role: 'owner',
  role_needed: { export: 'guest' },
} as unknown as Workspace
const project = { id: 'project', slug: 'project', name: 'Project' } as Project
const database: Database = {
  id: 'db',
  project_id: project.id,
  workspace_id: workspace.id,
  parent_id: null,
  title: 'Clients',
  description: '',
  icon: null,
  breadcrumbs: [],
  full_width: false,
  level_rank: 10,
  role: 'owner',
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
  properties: [{ id: 'title', name: 'Name', type: 'title', config: {}, deleted_at: null }],
  views: [
    {
      id: 'view',
      name: 'Items',
      layout: 'table',
      database_id: 'db',
      position: 0,
      config: {},
      filter_revision: 0,
      has_missing_properties: false,
      page_id: null,
      created_at: date,
      updated_at: date,
    },
  ],
}

function show() {
  globalThis.fetch = (async () =>
    Response.json({ detail: 'not stubbed' }, { status: 404 })) as typeof fetch
  post.mockResolvedValue({
    data: {
      rows: [],
      total: 0,
      next_cursor: null,
      groups: null,
      users: [],
      chart: null,
      filter_revision: 0,
    },
    response: { ok: true },
  })
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  client.setQueryData(queryKeys.me, { user: { id: 'me', name: 'Ada' } })
  client.setQueryData(databaseKeys.detail(database.id), database)
  render(
    <MemoryRouter>
      <QueryClientProvider client={client}>
        <Toaster>
          <TooltipProvider>
            <DatabaseScreen
              workspace={workspace}
              project={project}
              page={database as unknown as PageOut}
            />
          </TooltipProvider>
        </Toaster>
      </QueryClientProvider>
    </MemoryRouter>,
  )
  return screen.getByRole('button', { name: 'Database actions' })
}

beforeEach(async () => {
  await i18n.changeLanguage('en')
})

afterEach(() => {
  cleanup()
  vi.restoreAllMocks()
})

describe('the database menu', () => {
  it('opens Ask for a redo in its note, and gives the focus back to the menu', async () => {
    const user = userEvent.setup()
    const trigger = show()
    trigger.focus()
    await user.keyboard('{Enter}')
    screen.getByRole('menuitem', { name: 'Ask for a redo' }).focus()
    await user.keyboard('{Enter}')
    const dialog = await screen.findByRole('dialog', { name: 'Ask for a redo' })
    await waitFor(() => expect(screen.getByLabelText(/What needs to change/)).toHaveFocus())
    // The closing menu does not take the focus back once the dialog is open.
    await new Promise((resolve) => setTimeout(resolve, 50))
    expect(screen.getByLabelText(/What needs to change/)).toHaveFocus()
    await user.keyboard('{Escape}')
    await waitFor(() => expect(dialog).not.toBeInTheDocument())
    await waitFor(() => expect(trigger).toHaveFocus())
  })
})
